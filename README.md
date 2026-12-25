# 造物图谱 · Vibe Atlas

> 收录由 AI 参与创造的交互作品：游戏、影像、艺术与工具。可试玩、可溯源。

一个中文优先、暗色画廊风格的 AI 造物聚合站：**500 个真实开源项目**，每个项目都有高清截图、中文标题与标签、编辑评分与测评、用户反馈区。

## 站点

- 首页（发现）：筛选 + 搜索 + 卡片画廊
- 榜单：按编辑评分 / 热度分维度排行
- 项目详情：截图、预览、描述、评分雷达、测评、短评、来源与证据
- 提交：作品自荐表单
- 关于：收录标准、评分方法、证据分级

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
  data/          projects.json · search-index.json
tools/           数据采集、加工、建站脚本（Python 标准库）
data/            采集到的 JSONL 与 projects.json
cloud/schema.sql 云服务建表脚本（PostgreSQL + RLS）
```

## 本地预览

```bash
cd site && python3 -m http.server 3000
```

## 重新构建

```bash
python3 tools/build_site.py --data data/projects.json --out site
```

## 互动数据

收藏、「我玩过」、评分与短评默认存在浏览器 localStorage；站点内置 WorkBuddy 云服务适配层（`site/assets/js/cloud.js`），平台开启云服务并注入公开配置后自动启用登录与跨设备同步，未配置时完全静默。

## 许可

项目数据来源于各项目公开仓库与页面，版权归原作者所有；站点代码与数据整理可参考复用。
