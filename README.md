# maoyan-mcp（猫眼 + 大麦票务查询 MCP）

一个只读的 MCP（模型上下文协议）服务器：让 AI 助手查询猫眼电影排片/预售、
猫眼演出和大麦演出信息。只做查询，不下单、不抢票、不支付。

> **English summary**: A read-only MCP server (FastMCP) for querying
> Maoyan movie showtimes/presales and full-city Maoyan & Damai performance
> listings in China. Query-only — no ordering, no ticket grabbing, no
> payments.

## 功能（共 29 个工具）

### 跨平台演出发现与分类

| 工具 | 说明 | 需要登录 |
|---|---|---|
| `discover_performances` | **一键聚合猫眼 + 大麦**：无需关键词，按城市 + 精确日期/日期区间/快捷时间 + 分类 + 可选关键词并发查询双平台演出 | 否 |
| `list_categories` | 列出猫眼演出分类、大麦 14 细分分类、猫眼电影影厅类型与排序选项 | 否 |

### 猫眼电影 & 演出

| 工具 | 说明 | 需要登录 |
|---|---|---|
| `get_hot_movies` | 正在热映（全国热映榜） | 否 |
| `get_coming_movies` | 即将上映（按城市） | 否 |
| `search_movies` | 按片名搜索电影 | 否 |
| `get_movie_detail` | 电影详情：类型、导演、时长、评分、简介 | 否 |
| `list_cinemas` | 某城市影院列表，可按名/地址筛选 | 否 |
| `get_movie_showtimes_by_city` | 按电影 + 城市 + 任意已开预售日期 + 影厅类型（IMAX / 杜比全景声 / Dolby Cinema / CGS中国巨幕 / 4DX 等）查全城开票影院及所有开放预售日期 | 否 |
| `get_cinema_showtimes` | 某影院排片：场次时间、影厅、版本、语言；传 `movie_id` 可查该片全部远期预售排片 | 否 |
| `list_performances` | 猫眼全量演出列表（无需关键词）：按城市 + 日期/日期区间/快捷时间 + 15 个分类 + 5 种排序 + 分页 | 否 |
| `search_performances` | 猫眼演出全库关键词搜索（支持城市、分类、可选日期、分页） | 否 |
| `get_hot_performances` | 某城市热门演出精选榜 | 否 |
| `get_performance_detail` | 演出详情：时间、城市、场馆、地址、票价区间、开售时间、购票须知、实名/限购、简介等 | 否 |
| `get_performance_tickets` | 演出场次与票档：所有演出日期、每场时间、逐档名称/说明、价格与有票状态（支持按 `date` 过滤；预售专场或精确数字余票可传 `use_auth=true`） | **否**（预售专场/精确余票数可选登录） |
| `auth_status` / `import_cookie` / `logout` | 猫眼登录状态 / Cookie 导入 / 退出 | — |
| `send_sms_code` / `login_with_sms` | **暂未实现**（美团/点评登录需过滑块验证） | — |

### 大麦演出

大麦没有电影排片，只有演出。工具名都带 `damai_` 前缀。

| 工具 | 说明 | 需要登录 |
|---|---|---|
| `damai_list_performances` | 大麦全量演出列表（无需关键词）：服务端按城市 + 精确日期/日期区间/快捷时间 + 14 个细分分类（演唱会/音乐节/Livehouse/话剧音乐剧/脱口秀/相声/戏曲/音乐会/舞蹈舞剧/展览/沉浸式演出/儿童亲子/体育/演艺旅游）+ 排序 + 分页 | 否 |
| `damai_get_hot_performances` | 大麦某城市热门演出列表（服务端本城精准筛选，支持分类和可选日期） | 否 |
| `damai_search_performances` | 大麦按关键词搜演出（支持限定城市/分类/日期；未登录扫描本城前 300 条，登录后自动走大麦服务端搜索） | 否（登录后走服务端搜索） |
| `damai_get_performance_detail` | 演出详情：时间、城市、场馆、地址、票价区间、开售时间、艺人、巡演列表 | 否 |
| `damai_get_performance_tickets` | 演出场次与票档（大麦公开详情暂不返回场次列表，返回时间范围与票价区间） | 部分 |
| `damai_auth_status` / `damai_import_cookie` / `damai_logout` | 大麦登录状态 / Cookie 导入 / 退出 | — |
| `damai_send_sms_code` / `damai_login_with_sms` | **暂未实现**（淘宝/支付宝账号体系需滑块或扫码） | — |

## 安装

```bash
git clone https://github.com/xiandan-erizo/maoyan-mcp.git
cd maoyan-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

Python ≥ 3.10。依赖只有 `fastmcp` 和 `httpx`。

## 使用方式

### stdio（本机 MCP 客户端）

```json
{
  "mcpServers": {
    "maoyan": {
      "command": "/path/to/maoyan-mcp/.venv/bin/maoyan-mcp"
    }
  }
}
```

也可以直接跑：`.venv/bin/python -m maoyan_mcp`。

### 冒烟测试（无需登录，真实联网查询）

```bash
.venv/bin/python scripts/smoke.py                 # 猫眼电影 + 演出
.venv/bin/python scripts/smoke_damai.py           # 大麦演出列表 / 搜索 / 详情
```

## 登录（可选）

**绝大多数查询不需要登录**（包括猫眼演出列表、搜索、详情、逐场票档与有票状态，以及大麦全城按日列表与详情）。

仅在以下场景需要导入 Cookie：
1. **猫眼预售专场或精确数字余票**（`get_performance_tickets(..., use_auth=True)`）：在浏览器登录[大众点评](https://www.dianping.com)（与猫眼同手机号），复制 `.dianping.com` 的 `dper` 值，调 `import_cookie` 传入 `dper=<值>`。凭证保存在本机 `~/.maoyan-mcp/auth.json`（`0600`）。
2. **大麦服务端全库关键词搜索**：在浏览器登录[大麦](https://www.damai.cn)，复制 `.damai.cn` 的 `cookie2`、`tb_token_` 等完整 Cookie 串，调 `damai_import_cookie` 导入。凭证保存在本机 `~/.maoyan-mcp/damai_auth.json`（`0600`）。

## 已知限制（诚实说明，不伪造数据）

- **猫眼电影售价不完整**：电影场次的普通售价是猫眼“石墨字体”加密的，本项目不猜价格，`sell_price` 返回空，只返回明文影城卡价 `vip_price`（如有）及影院列表起售价。
- **猫眼电影排片天数**：`get_cinema_showtimes` 未传 `movie_id` 时上游默认返回近期 3 天；传入 `movie_id`（或先用 `get_movie_showtimes_by_city`）可查询该片全部已开放预售的远期日期。
- **大麦逐场余票不可用**：大麦公开的 H5 详情接口目前返回的 `performBases` 为空，无法拿到场次 ID；工具如实返回演出时间范围与票价区间。如需逐场票档与有票状态，可同时在猫眼侧调用 `get_performance_tickets`（免登录）。

## 免责声明

- 本项目与猫眼、大麦无关，是非官方的个人学习/研究项目。
- 请遵守猫眼、大麦的服务条款；仅以普通浏览的频率查询，不要高频抓取，不要用于批量爬取或抢票。
- 两家接口都未公开，随时可能变更或加风控；接口失效时工具会返回明确的上游错误，而不是假数据。

## License

MIT
