# flight-watch — 北京或上海直飞多伦多的往返商务舱

去程从北京或上海直飞多伦多，出发日期为 **2027 年 2 月 1 日至 10 月 31 日**（含首尾，按中国当地日期）。返程从多伦多直飞原出发城市。1 位成人的往返含税总价 **严格低于 CA$3,000** 时推送 Telegram。CA$3,000 整不触发提醒。

| 平台 | 出发地 | 目的地 |
|---|---|---|
| Google Flights | 北京首都（PEK）或上海浦东（PVG） | 多伦多皮尔逊（YYZ） |
| Trip.com | 北京（BJS）或上海（SHA）城市范围 | 多伦多（YTO）城市范围 |

去程和回程均要求直飞。返程可从去程当天起一直到查询日起 365 天内，也可跨过 10 月或跨年。两个平台每轮抽查不同的日期组合并保存进度，Trip.com 还会复查 Google 上价格较低的组合。实际可售日期由平台决定。

## 部署到树莓派

```bash
ssh <user>@10.0.0.33
git clone https://github.com/ilovefood2/flight-watch.git ~/flight-watch
bash ~/flight-watch/deploy/install.sh     # 第一次会生成 .env
nano ~/flight-watch/.env                  # 填 Telegram token / chat id
bash ~/flight-watch/deploy/install.sh     # 再跑一次装 systemd timer
```

装好之后：

```bash
systemctl --user list-timers flight-watch.timer   # 下次运行时间
systemctl --user start flight-watch.service       # 立刻跑一次
journalctl --user -u flight-watch.service -f      # 看日志
```

Telegram 凭据和每轮扫描数量保存在 `~/flight-watch/.env`。航线、出发窗口和价格上限统一定义在 `scripts/watch.py`。更新到此版本后，旧单程价格不参与往返比价。

**为什么用树莓派而不是 GitHub Actions**：
1. GitHub 的定时任务实测平均 **96 分钟**才跑一次（cron 写的是 30 分钟），最慢 223 分钟
2. GitHub runner 用 Azure 数据中心 IP，**实测会被 Google 软封**（返回 200 但页面无价格）
3. 树莓派是住宅 IP + 真 cron，两个问题都没有

## 已知限制

- **看不见东航。** Google 的服务端 HTML 对东航只写 `Total price is unavailable`，
  真实价格是浏览器端 JS 补的。脚本检测到这个标记时会在提醒里标 ⚠️，但拿不到数字。
  2026-09-02 实测 AC 12,188、东航 7,090 —— **这个盲区恰好在 AC 最贵时最严重**。
- 两家平台独立报价。扫描器无法将最低价关联到具体航班，提醒中的链接可用于核对承运航司和航班号。
- 价格按 1 位成人的含税往返票计算。

## 文件

```
scripts/scan.py                     抓价 + 比对 + 生成 alerts.json
scripts/notify.py                   推 Telegram
scripts/issue_body.py               Telegram 挂了时的 GitHub Issue 兜底
deploy/install.sh                   树莓派一键安装
deploy/flight-watch.{service,timer} systemd 单元
state/prices.json                   价格历史
```
