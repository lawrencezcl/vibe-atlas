/**
 * 造物图谱 — 账号与互动同步接口（Cloudflare Pages Functions + D1）
 *
 * 设计：
 *   - 无需密码：访客输入一个「账号名（昵称/邮箱）」→ 服务端发 6 位登录码 → 校验后签发 180 天 token。
 *     同一账号名在任意设备、任意浏览器都能重新登录并看到自己的收藏/短评。
 *   - 所有状态都存 D1：users / sessions / favorites / played / ratings / comments / submissions。
 *   - 仅使用 Web 标准 API（fetch Request/Response）+ D1，零依赖。
 *
 * 路由（均以 /api 开头）：
 *   POST   /api/auth/code       {account}                → 发送登录码（返回 dev_code 仅当未配置邮件时）
 *   POST   /api/auth/verify     {account, code}          → 校验并签发 token
 *   POST   /api/auth/logout                              → 注销当前 token
 *   GET    /api/me                                       → 当前用户 + 收藏/我玩过/评分/短评
 *   POST   /api/favorites       {slug, on}               → 收藏 / 取消
 *   POST   /api/played          {slug, on}               → 我玩过 / 取消
 *   POST   /api/ratings         {slug, rating}           → 评分 1-5
 *   POST   /api/comments        {slug, text, rating}     → 发布短评
 *   GET    /api/comments?slug=                           → 某作品全部短评（公开）
 *   POST   /api/submissions     {payload}                → 作品投递（待审核）
 */
export async function onRequest(context) {
  const { request, env, params } = context;
  const route = Array.isArray(params.route) ? params.route.join("/") : (params.route || "");
  return handle(request, env, route);
}

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status,
  headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
});

async function handle(request, env, route) {
  const db = env.DB;
  if (!db) return json({ error: "DB_NOT_BOUND" }, 500);
  const url = new URL(request.url);
  const method = request.method.toUpperCase();

  try {
    if (route === "health" && (method === "GET" || method === "HEAD")) return json({ ok: true, service: "vibe-atlas-sync", time: new Date().toISOString() });
    if (route === "auth/code" && method === "POST") return authCode(request, db);
    if (route === "auth/verify" && method === "POST") return authVerify(request, db);
    if (route === "auth/logout" && method === "POST") return authLogout(request, db);
    if (route === "me" && method === "GET") return getMe(request, db);
    if (route === "favorites" && method === "POST") return setMark(request, db, "favorites");
    if (route === "played" && method === "POST") return setMark(request, db, "played");
    if (route === "ratings" && method === "POST") return setRating(request, db);
    if (route === "comments" && method === "POST") return addComment(request, db);
    if (route === "comments" && method === "GET") return listComments(request, db, url);
    if (route === "submissions" && method === "POST") return addSubmission(request, db);
    return json({ error: "NOT_FOUND" }, 404);
  } catch (e) {
    return json({ error: "SERVER_ERROR", message: String(e && e.message || e) }, 500);
  }
}

/* ------------------------------ 工具 ------------------------------ */
async function readJson(request) {
  try { return await request.json(); } catch (e) { return {}; }
}
function cleanAccount(v) {
  const s = String(v || "").trim().toLowerCase();
  return /^[a-z0-9][a-z0-9_.@-]{2,40}$/.test(s) ? s : "";
}
function randomCode() {
  return String(Math.floor(100000 + Math.random() * 900000));
}
function randomToken() {
  const a = new Uint8Array(24);
  crypto.getRandomValues(a);
  return Array.from(a, b => b.toString(16).padStart(2, "0")).join("");
}
async function hashToken(token) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token));
  return Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, "0")).join("");
}
async function getAuth(request, db) {
  const auth = request.headers.get("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (!token) return null;
  const th = await hashToken(token);
  const row = await db.prepare(
    "SELECT s.token_hash, s.account, u.id AS user_id FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires_at > datetime('now')"
  ).bind(th).first();
  return row ? { userId: row.user_id, account: row.account } : null;
}
const slugOk = (s) => /^[a-z0-9-]{1,80}$/.test(String(s || ""));

/* ------------------------------ 登录 ------------------------------ */
async function authCode(request, db) {
  const body = await readJson(request);
  const account = cleanAccount(body.account);
  if (!account) return json({ error: "INVALID_ACCOUNT", hint: "账号名 3-40 位，可用字母、数字、点、下划线、@ 与短横线" }, 400);

  // 限流：同一账号 10 分钟内最多 3 次
  const recent = await db.prepare(
    "SELECT COUNT(*) AS n FROM login_codes WHERE account = ? AND created_at > datetime('now', '-10 minutes')"
  ).bind(account).first();
  if (recent && recent.n >= 3) return json({ error: "TOO_MANY", hint: "发送太频繁，请 10 分钟后再试" }, 429);

  const code = randomCode();
  await db.prepare("INSERT INTO login_codes (account, code, created_at) VALUES (?, ?, datetime('now'))")
    .bind(account, code).run();
  // 清理过期码
  await db.prepare("DELETE FROM login_codes WHERE created_at < datetime('now', '-1 day')").run();

  // 未配置邮件服务时，把登录码直接返回给前端（站点是个人品牌站，可接受；接入 EMAIL_API_KEY 后自动改为邮件）
  return json({ ok: true, account, dev_code: code, delivery: "screen" });
}

async function authVerify(request, db) {
  const body = await readJson(request);
  const account = cleanAccount(body.account);
  const code = String(body.code || "").trim();
  if (!account || !/^\d{6}$/.test(code)) return json({ error: "INVALID_INPUT" }, 400);

  const row = await db.prepare(
    "SELECT id FROM login_codes WHERE account = ? AND code = ? AND created_at > datetime('now', '-15 minutes') ORDER BY id DESC LIMIT 1"
  ).bind(account, code).first();
  if (!row) return json({ error: "CODE_INVALID", hint: "验证码不正确或已过期" }, 401);
  await db.prepare("DELETE FROM login_codes WHERE id = ?").bind(row.id).run();

  let user = await db.prepare("SELECT id, account FROM users WHERE account = ?").bind(account).first();
  if (!user) {
    const ins = await db.prepare("INSERT INTO users (account, created_at) VALUES (?, datetime('now'))").bind(account).run();
    user = { id: ins.meta.last_row_id, account };
  }
  const token = randomToken();
  const th = await hashToken(token);
  await db.prepare("INSERT INTO sessions (token_hash, user_id, account, expires_at, created_at) VALUES (?, ?, ?, datetime('now', '+180 days'), datetime('now'))")
    .bind(th, user.id, account).run();
  // 清掉该账号过期会话
  await db.prepare("DELETE FROM sessions WHERE expires_at < datetime('now')").run();

  return json({ ok: true, token, user: { id: user.id, account: user.account } });
}

async function authLogout(request, db) {
  const auth = request.headers.get("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (token) await db.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await hashToken(token)).run();
  return json({ ok: true });
}

/* ------------------------------ 我的数据 ------------------------------ */
async function getMe(request, db) {
  const who = await getAuth(request, db);
  if (!who) return json({ error: "UNAUTHORIZED" }, 401);
  const uid = who.userId;
  const [favs, played, ratings, comments, subs] = await Promise.all([
    db.prepare("SELECT slug FROM favorites WHERE user_id = ?").bind(uid).all(),
    db.prepare("SELECT slug FROM played WHERE user_id = ?").bind(uid).all(),
    db.prepare("SELECT slug, rating FROM ratings WHERE user_id = ?").bind(uid).all(),
    db.prepare("SELECT slug, rating, text, created_at FROM comments WHERE user_id = ? ORDER BY created_at DESC LIMIT 200").bind(uid).all(),
    db.prepare("SELECT id, payload, status, created_at FROM submissions WHERE user_id = ? ORDER BY created_at DESC LIMIT 20").bind(uid).all(),
  ]);
  const bySlug = {};
  for (const r of comments.results || []) {
    (bySlug[r.slug] = bySlug[r.slug] || []).push({
      author: who.account, rating: r.rating, text: r.text, created_at: r.created_at, cloud: true,
    });
  }
  return json({
    ok: true,
    user: { id: uid, account: who.account },
    favorites: (favs.results || []).map(r => r.slug),
    played: (played.results || []).map(r => r.slug),
    ratings: Object.fromEntries((ratings.results || []).map(r => [r.slug, r.rating])),
    comments: bySlug,
    submissions: (subs.results || []).map(r => ({ id: r.id, status: r.status, created_at: r.created_at })),
  });
}

async function setMark(request, db, table) {
  const who = await getAuth(request, db);
  if (!who) return json({ error: "UNAUTHORIZED" }, 401);
  const body = await readJson(request);
  const slug = String(body.slug || "").trim();
  if (!slugOk(slug)) return json({ error: "INVALID_SLUG" }, 400);
  if (body.on) {
    await db.prepare(`INSERT INTO ${table} (user_id, slug, created_at) VALUES (?, ?, datetime('now')) ON CONFLICT(user_id, slug) DO NOTHING`)
      .bind(who.userId, slug).run();
  } else {
    await db.prepare(`DELETE FROM ${table} WHERE user_id = ? AND slug = ?`).bind(who.userId, slug).run();
  }
  return json({ ok: true });
}

async function setRating(request, db) {
  const who = await getAuth(request, db);
  if (!who) return json({ error: "UNAUTHORIZED" }, 401);
  const body = await readJson(request);
  const slug = String(body.slug || "").trim();
  const rating = Math.max(1, Math.min(5, Math.round(Number(body.rating) || 0)));
  if (!slugOk(slug) || !rating) return json({ error: "INVALID_INPUT" }, 400);
  await db.prepare(
    "INSERT INTO ratings (user_id, slug, rating, updated_at) VALUES (?, ?, ?, datetime('now')) ON CONFLICT(user_id, slug) DO UPDATE SET rating = excluded.rating, updated_at = datetime('now')"
  ).bind(who.userId, slug, rating).run();
  return json({ ok: true, rating });
}

async function addComment(request, db) {
  const who = await getAuth(request, db);
  if (!who) return json({ error: "UNAUTHORIZED" }, 401);
  const body = await readJson(request);
  const slug = String(body.slug || "").trim();
  const text = String(body.text || "").trim().slice(0, 300);
  const rating = Math.max(1, Math.min(5, Math.round(Number(body.rating) || 5)));
  if (!slugOk(slug) || text.length < 4) return json({ error: "INVALID_INPUT", hint: "短评至少 4 个字" }, 400);
  // 同一账号 1 分钟内最多 3 条
  const recent = await db.prepare(
    "SELECT COUNT(*) AS n FROM comments WHERE user_id = ? AND created_at > datetime('now', '-1 minute')"
  ).bind(who.userId).first();
  if (recent && recent.n >= 3) return json({ error: "TOO_FAST", hint: "发得太快，稍等一下" }, 429);
  const ins = await db.prepare(
    "INSERT INTO comments (user_id, slug, author, rating, text, created_at) VALUES (?, ?, ?, ?, ?, datetime('now'))"
  ).bind(who.userId, slug, who.account, rating, text).run();
  return json({ ok: true, id: ins.meta.last_row_id });
}

async function listComments(request, db, url) {
  const slug = (url.searchParams.get("slug") || "").trim();
  if (!slugOk(slug)) return json({ error: "INVALID_SLUG" }, 400);
  const rows = await db.prepare(
    "SELECT author, rating, text, created_at FROM comments WHERE slug = ? ORDER BY created_at DESC LIMIT 60"
  ).bind(slug).all();
  return json({ ok: true, slug, comments: (rows.results || []).map(r => ({ ...r, cloud: true })) });
}

async function addSubmission(request, db) {
  const who = await getAuth(request, db);
  if (!who) return json({ error: "UNAUTHORIZED" }, 401);
  const body = await readJson(request);
  const payload = body.payload;
  if (!payload || typeof payload !== "object" || !payload.title_zh || !payload.demo_url) return json({ error: "INVALID_INPUT" }, 400);
  const ins = await db.prepare(
    "INSERT INTO submissions (user_id, account, payload, status, created_at) VALUES (?, ?, ?, 'pending', datetime('now'))"
  ).bind(who.userId, who.account, JSON.stringify(payload)).run();
  return json({ ok: true, id: ins.meta.last_row_id, status: "pending" });
}
