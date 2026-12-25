# 造物图谱 · Vibe Atlas

> 收录由 AI 参与创造的交互作品：游戏、影像、艺术与工具。可试玩、可溯源。

一个中文优先、暗色画廊风格的 AI 造物聚合站：**500 个真实开源项目**，每个项目都有高清截图、中文标题与标签、编辑评分与测评、用户反馈区。

## 站点

- 首页（发现）：筛选 + 搜索 + 卡片画廊
- 榜单：按编辑评分 / 热度分维度排行
- 项目详情：截图、预览、描述、评分雷达、测评、短评、来源与证据
- 提交：作品自荐表单（登录后可投递到云端审核队列）
- 关于：收录标准、评分方法、证据分级
- SEO 落地页：4 个分类页 `c/`、28 个 AI 模型页 `m/`、标签页 `t/`、引擎页 `e/`（共 144 个）
- GEO：`llms.txt`、`robots.txt`（显式放行 16 个 AI 爬虫）、`data/dataset.jsonld`、每页 JSON-LD

生产地址：<https://vibeatlas.threejsgame.com>

## 数据规模

| 维度 | 数值 |
|---|---|
| 项目总数 | 500 |
| 分类 | 游戏 307 / 影像 73 / 艺术 70 / 工具 50 |
| 评分均值 | 7.52（标准差 0.559） |
| AI 模型标签 | 30 个 |
| 高清截图 | 500 张（1280×720 WebP） |
| 动态预览 | 319 张 |

## 目录结构

```
site/            可直接部署的静态站点（零外部 CDN）
  assets/        css / js / shots / previews / vendor
  p/             500 个项目详情页
  c/ m/ t/ e/    144 个 SEO 落地页（分类 / 模型 / 标签 / 引擎）
  data/          projects.json · search-index.json · dataset.jsonld
  sitemap.xml · robots.txt · llms.txt
tools/           数据采集、加工、建站脚本（Python 标准库）
data/            采集到的 JSONL 与 projects.json
functions/       Cloudflare Pages Functions（/api/*：账号同步 + 短评 + 投递）
cloud/           d1-schema.sql（Cloudflare D1 建表）· schema.sql（WorkBuddy 云服务版）
```

## 本地预览

```bash
cd site && python3 -m http.server 3000
```

## 重新构建

```bash
python3 tools/build_site.py --data data/projects.json --out site
```

## 互动数据与账号同步

收藏、「我玩过」、评分与短评默认存在浏览器 localStorage。点击导航栏右上角「登录同步」即可用一个账号名（无需密码）登录：服务端签发 6 位登录码 → 校验后签发 180 天 token → 记录写入 Cloudflare D1，换设备重新登录也能看到。首次登录会把本浏览器里独有的收藏与短评合并上云。

- 前端：`site/assets/js/sync.js`（`window.VibeAtlasSync`），`app.js` 通过 `VC()` 在 sync.js 与云服务适配层 `cloud.js` 之间二选一。
- 后端：`functions/api/[[route]].js`，路由：`/api/health`、`/api/auth/{code,verify,logout}`、`/api/me`、`/api/favorites`、`/api/played`、`/api/ratings`、`/api/comments`、`/api/submissions`。
- 数据表：`cloud/d1-schema.sql`（users / login_codes / sessions / favorites / played / ratings / comments / submissions），执行：
  `wrangler d1 execute vibe-atlas-db --file=cloud/d1-schema.sql --remote`
- Pages 项目需绑定 D1：`deployment_configs.production.d1_databases = {"DB":{"id":"<database_id>"}}`。
- 当前未接入邮件服务，登录码以「演示模式」直接显示在弹层里；接入邮件后可撤掉 `dev_code` 返回。

## 许可

项目数据来源于各项目公开仓库与页面，版权归原作者所有；站点代码与数据整理可参考复用。
