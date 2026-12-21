---
title: "怎么调用接口"
description: "登录、选企业、开一张单、处理错误和断网重试。"
weight: 10
type: docs
---

所有接口都在 `/api` 下面，收发 JSON。完整列表见[全部接口](/api/app/)。

## 登录和选企业

1. `POST /api/login`，内容 `{"phone": "13800000000", "password": "…"}`。网页拿到 Cookie `erp_session`。手机 App 请求时带 `x-erp-app: 1`，回复里会给 `token`，之后每个请求带 `Authorization: Bearer <token>`。
2. `GET /api/me` 返回账号、能进的企业、当前企业、岗位、权限、能否看成本和企业所在地的当前时间。
3. 在几家企业上班的人用 `POST /api/choose` 切换，内容 `{"company": 企业编号}`。还没选企业时，业务接口回复 409 和 `code: choose`。

用 Cookie 时，改数据的请求必须带请求头 `x-erp: 1`，否则回复 403。这样别的网站没法借用户的登录偷偷下单。

## 手机和电脑 App

App 里的页面不在服务器的地址上：iOS 是 `capacitor://localhost`，安卓是 `https://localhost`。服务器按 `ERP_APP_ORIGINS` 放行这些来源，不返回允许带凭据跨域的响应头。App 自己不带 Cookie，用登录凭证访问接口。

- 每个请求带 `X-ERP-App: ios`（或 `android`、`desktop`），登录时据此把 `token` 放在回复里。收好它，之后每个请求带 `Authorization: Bearer <token>`。退出登录时丢掉它。
- 每个请求带 `X-ERP-Native: <外壳级别>`，见[远程下发](/docs/remote/)。
- 低于 `ERP_MIN_APP_VERSION` 时回复 426 和 `code: upgrade`，`need` 是至少要升到的版本。App 先看有没有能远程下发的新页面，没有才整页提示去应用商店升级。
- 导出的文件、商品图片也用同样的请求头去取，不能直接把接口地址交给图片标签或浏览器下载。
- 面容 ID 登录：登录后 `POST /api/devices`，内容 `{"name": "iPhone"}`，回复 `{"id", "secret"}`。`secret` 只给这一次，App 存进钥匙串。下次刷脸取出来，`POST /api/login/device`，内容 `{"id", "secret"}`，回复和密码登录一样。钥匙作废或不对时回复 401，App 要删掉本机记录、改用密码登录；连错几次和密码一样回复 429。关掉用 `DELETE /api/devices/{id}`，只能关自己的。改密码、被重设密码时，这个账号的设备钥匙全部作废。

这些都由 `apps/web/src/native.ts` 和 `api.ts` 处理好了，页面不用管自己在哪一端。

## 页面版本

网页和 App 的每个请求都带 `X-ERP-Version: <正在用的页面版本>`。服务器在回复头 `X-ERP-Bundle` 里说这个客户端该用哪一版页面（空表示不用换），客户端据此[远程下发](/docs/remote/)。这个回复头只出现在核对过登录（或刚登录、刚换企业）的回复和 426 里，没登录的回复不带；客户端只看 2xx 回复里的。正在用的版本被撤回时，除 `/api/app/` 开头的接口外一律回复 426 和 `code: reload`，客户端换回别的版本。

| 接口 | 用途 |
|---|---|
| `GET /api/app/check?version=` | 不用登录。回复 `{"allowed": true/false}`，App 启动时原生层用它判断这一版是否已撤回 |
| `POST /api/app/report` | 新页面试用失败时报告 `{"version", "reason"}`，带着平常的版本、平台、外壳级别请求头。登录了才计数，不会回复 401 |
| `GET /b/<版本>/<文件>` | 下载某个页面版本的文件，含清单 `bundle.json` 和签名 `bundle.sig`，只发试点和已发布的版本 |

### 安卓后台待办

`GET /api/home/reminders` 使用同一登录凭证和版本号。`scope` 是当前账号和企业编号的组合，`counts` 按首页待办链接统计，只含当前岗位、仓库和本人范围内数量大于零的分类。下面是示意回复。

```json
{"scope":"1:2","counts":{"/docs/sale?status=draft":2,"/stock?state=low":1}}
```

系统任务会比对本机登记的身份和分类数量。身份不符、登录失效、企业不可用时停止，页面版本被撤回或太旧时跳过这一次，网络出错则保留上次成功的结果。锁屏通知不包含账号、企业、金额、单号或具体数量。详见[安卓 App](/docs/android/)。

## 数字和日期

- 金额、单价、数量都用字符串，例如 `"12.5"`。金额最多 2 位小数，单价 4 位，数量 6 位。不要用浮点数计算。
- 日期是 `"2026-12-20"`，时间带时区，例如 `"2026-12-20T09:30:00+08:00"`，已经换成企业所在地的时间。
- 列表接口用 `page` 和 `size` 分页，`size` 最大 500，回复里有 `rows`、`count`。

## 开一张单

```http
POST /api/docs
x-erp: 1
Content-Type: application/json

{
  "key": "6f1c0b3e9a7d4c2e8b5a1f0d3c6e9b72",
  "type": "sale",
  "party": 1203,
  "warehouse": 1001,
  "lines": [{"product": 1105, "qty": "3", "price": "12"}],
  "paid": "10",
  "paid_fund": 1002,
  "approve": true
}
```

- `key` 由调用方生成，每张新单一个，重试时不变。
- `type` 可以是 `sale` 销售单、`sale_return` 销售退货、`sale_order` 销售订单、`purchase` 进货单、`purchase_return` 进货退货、`purchase_order` 进货订单、`stock_in` 其他入库、`stock_out` 其他出库、`transfer` 调拨、`count` 盘点。
- 销售类单据按填的价格算。没有改价权限的人，价格只能是资料里的批发价或零售价、这个客户的上次成交价、原单上的价、适用的客户等级价或通过整组校验的套餐价，否则拒绝；低于最低售价另要权限。看不到成本的人开进货类单据时不用填价格，服务器按原单或商品进价算。单位换算和金额合计都以服务器算的为准。
- `approve: true` 表示保存后直接审核。企业关掉“保存就生效”时，只有有审核权限的人才能这样做。
- 退货和订单转单要带 `src`（原单）和每行的 `src_line`（原单第几行）。先用 `GET /api/docs/{原单}/turn?to=sale_return` 取出还能退的行。

审核、反审核、作废都用 `POST /api/docs/{编号}/act`，内容 `{"do": "approve"}`，`do` 还可以是 `unapprove`、`void`，订单还有 `close` 终止和 `reopen` 恢复。

### 零售和积分

- 收银用 `POST /api/retail/checkout`，带同一客户、仓库、商品和实收金额。扫码添加的套餐应保留 `kits` 中的版本、套数、价格类型及连续行范围。
- 查询小票用 `GET /api/retail/tickets`，按商品查看时加 `detail=true`。普通单据详情返回 `ticket_kind` 时，按 `can.retail_return` 和 `can.exchange` 显示专用入口。
- 原单退款先提交 `POST /api/retail/return/preview`，带原单编号、行号和本次退货数量。确认金额、退款账户和积分后再提交 `POST /api/retail/return`。同一份退款重试要沿用原来的 `key`。
- 用 `GET /api/retail/points/{客户编号}` 核对可用积分，使用 `POST /api/exchanges` 保存兑换，状态操作走 `POST /api/exchanges/{编号}/act`。兑换单与零售小票的状态限制见[收银、退货和对账](/business/retail/)。

## 出错时

回复里一定有 `error`，是可以直接给用户看的中文。有的还带 `code` 或 `field`，供程序判断。

| 状态 | 什么意思 | 常见的 `code` |
|---|---|---|
| 401 | 没登录、登录过期，或手机号密码不对 | |
| 402 | 企业到期，或账号数用完 | `expired`、`seats` |
| 403 | 没有权限、员工已停用、企业已暂停，或请求来源不对 | `disabled`、`frozen` |
| 404 | 不存在。别家企业的东西也一律回复不存在 | |
| 409 | 和现有数据冲突：库存不够、低于最低售价、已经结账、同一编号内容不同、资料被别人改过、还没选企业 | `short`、`low`、`repeated`、`changed`、`choose` |
| 422 | 填得不对，`field` 指出是哪一项 | |
| 426 | 页面版本太旧，`need` 是至少要升到的版本；或者正在用的页面版本已撤回 | `upgrade`、`reload` |
| 429 | 密码输错太多次，10 分钟后再试 | |
| 503 | 服务器正忙，请稍后重试 | `retry` |

## 断网和重试

提交时由服务器从登录会话确定企业和业务库。搬库或切主期间收到 503 时保留原请求键。若企业做过按时间点恢复，先由业务负责人核对恢复点之后的单据和收付款，再决定补录。

- 查询可以放心重试。
- 开单、收付款带着同一个 `key` 重试。服务端按企业和请求键去重，核对内容并提交确认写入后返回原单，不会开出两张。内容改过再用同一个 `key` 提交会得到 409 `repeated`。
- 审核、反审核、作废、终止也可以重试。单据已经是要的状态时，服务器直接回复成功，不会做两次。
- 网页遇到 503 `retry` 或网络中断时，只自动重试上面这几种请求。改资料、改设置这类请求交给用户决定。
- 打印次数的动作 `printed` 每次都会增加一次，网络中断时不要自动重发。安卓在系统接单、小票机回报有纸或操作员确认出纸后才请求记次。成功回复是最新单据，详情页显示其中的 `printed` 次数。
- 改商品和客户时带上打开时拿到的 `version`。别人改过就会得到 409 `changed`，重新打开再改。
