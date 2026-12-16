# maoyan-mcp（电影 + 演出票务查询 MCP）

一个只读的 MCP（模型上下文协议）服务器：按**商品/意图分类**（电影、演出），
自动聚合**猫眼**与**大麦**的数据并在返回值里标注中文来源（`"猫眼"` / `"大麦"`），
也支持通过 `source` 参数指定只查某一家。只做查询，不下单、不抢票、不支付。

## 功能（共 9 个工具，日常全部免登录）

### 演出（默认并发查猫眼 + 大麦，可传 `source="猫眼"` / `"大麦"`）

| 工具 | 说明 |
|---|---|
| `find_performances` | 找演出：不传 `keyword` 时按城市 + 单日/日期区间/快捷时间 + 分类 + 排序逛全城演出；传 `keyword` 时搜演出。默认 `source="全部"` 聚合猫眼和大麦，每条标注 `source` |
| `get_performance_detail` | 演出详情（场馆、地址、时间、票价区间、开售时间、艺人、实名/限购、购票须知等）；`source` 可传 `"猫眼"` / `"大麦"` / `"自动"` |
| `get_performance_tickets` | 演出的场次与票档余票；`source` 可传 `"猫眼"` / `"大麦"` / `"自动"`。猫眼支持免登录查全部演出日期、每场时间及逐档价格与有票状态（支持传 `date` 过滤） |

### 电影（数据来源：猫眼）

| 工具 | 说明 |
|---|---|
| `find_movies` | 找电影：`mode="热映" / "待映" / "搜索"`（传了 `keyword` 自动走搜索） |
| `get_movie_detail` | 电影详情：类型、导演、演员、时长、评分、简介 |
| `find_cinemas` | 找影院：不传 `movie_id` 查城市影院；传 `movie_id` + `date` + `hall_type`（如 `IMAX` / `杜比全景声` / `Dolby Cinema` / `CGS中国巨幕` / `4DX`）查全城远期预售开票影院及所有已开放预售日期 |
| `get_cinema_showtimes` | 影院具体排片（时间、影厅、版本、语言、影城卡价）；传 `movie_id` 可查该片全部远期预售日期 |

### 辅助与凭证

| 工具 | 说明 |
|---|---|
| `list_filters` | 列出支持的平台来源、演出分类、时间快捷筛选、排序方式和电影影厅类型 |
| `manage_auth` | 可选的登录凭证管理：`action="状态" / "导入" / "退出"` + `source="全部" / "猫眼" / "大麦"` |

## 安装

```bash
git clone https://github.com/xiandan-erizo/maoyan-mcp.git
cd maoyan-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

Python ≥ 3.10。依赖只有 `fastmcp` 和 `httpx`。

## 使用方式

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

冒烟测试（无需登录，真实联网查询）：

```bash
.venv/bin/python scripts/smoke.py
.venv/bin/python scripts/smoke_damai.py
```

## 登录（可选）

**绝大多数查询不需要登录。** 仅以下两种场景需要通过 `manage_auth(action="导入", source=..., cookie=...)` 导入 Cookie：

1. **猫眼预售专场或精确数字余票**：登录[大众点评](https://www.dianping.com)后取 `.dianping.com` 的 `dper`，传 `source="猫眼", cookie="dper=..."`（保存于 `~/.maoyan-mcp/auth.json`，权限 `0600`）。
2. **大麦服务端全库关键词搜索**：登录[大麦](https://www.damai.cn)后取 `.damai.cn` 的 `cookie2`、`tb_token_` 等完整 Cookie 串，传 `source="大麦", cookie="..."`（保存于 `~/.maoyan-mcp/damai_auth.json`，权限 `0600`）。

## 已知限制（诚实说明，不伪造数据）

- **猫眼电影普通售价为空**：电影场次售价为猫眼“石墨字体”加密，不猜数字，`sell_price` 留空，保留影城卡价 `vip_price`（如有）及影院起售价。
- **影院排片未公开“计划放票时间”**：可查到已开放的全部远期预售日期和场次，但影院何时放票上游无字段。
- **大麦逐场票档不可用**：大麦公开 H5 详情接口当前不返回场次列表（`performBases` 为空），只返回演出时间范围与票价区间；如需逐场票档与有票状态，可在猫眼侧查看同名演出。

## License

MIT
