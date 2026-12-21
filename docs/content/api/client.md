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

- 登录时带 `X-ERP-App: 1`，把回复里的 `token` 收好，之后每个请求带 `Authorization: Bearer <token>`。退出登录时丢掉它。
- 每个请求带 `X-ERP-Version: <App 版本>`。低于 `ERP_MIN_APP_VERSION` 时回复 426 和 `code: upgrade`，`need` 是至少要升到的版本，App 要整页提示升级。
- 导出的文件、商品图片也用同样的请求头去取，不能直接把接口地址交给图片标签或浏览器下载。

这些都由 `apps/web/src/native.ts` 和 `api.ts` 处理好了，页面不用管自己在哪一端。

### 安卓后台待办

`GET /api/home/reminders` 使用同一登录凭证和版本号。`scope` 是当前账号和企业编号的组合，`counts` 按首页待办链接统计，只含当前岗位、仓库和本人范围内数量大于零的分类。下面是示意回复。

```json
{"scope":"1:2","counts":{"/docs/sale?status=draft":2,"/stock?state=low":1}}
```

系统任务会比对本机登记的身份和分类数量。身份不符、登录失效、企业不可用或版本过旧时停止，网络出错则保留上次成功的结果。锁屏通知不包含账号、企业、金额、单号或具体数量。详见[安卓 App](/docs/android/)。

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
- 销售类单据按填的价格算。没有改价权限的人，价格只能是资料里的批发价或零售价、这个客户的上次成交价，或原单上的价，否则拒绝；低于最低售价另要权限。看不到成本的人开进货类单据时不用填价格，服务器按原单或商品进价算。单位换算和金额合计都以服务器算的为准。
- `approve: true` 表示保存后直接审核。企业关掉“保存就生效”时，只有有审核权限的人才能这样做。
- 退货和订单转单要带 `src`（原单）和每行的 `src_line`（原单第几行）。先用 `GET /api/docs/{原单}/turn?to=sale_return` 取出还能退的行。

审核、反审核、作废都用 `POST /api/docs/{编号}/act`，内容 `{"do": "approve"}`，`do` 还可以是 `unapprove`、`void`，订单还有 `close` 终止和 `reopen` 恢复。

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
| 426 | App 版本太旧，`need` 是至少要升到的版本 | `upgrade` |
| 429 | 密码输错太多次，10 分钟后再试 | |
| 503 | 服务器正忙，请稍后重试 | `retry` |

## 断网和重试

- 查询可以放心重试。
- 开单、收付款带着同一个 `key` 重试。已经存好的会直接返回原单，不会开出两张。内容改过再用同一个 `key` 提交会得到 409 `repeated`。
- 审核、反审核、作废、终止也可以重试。单据已经是要的状态时，服务器直接回复成功，不会做两次。
- 网页遇到 503 `retry` 或网络中断时，只自动重试上面这几种请求。改资料、改设置这类请求交给用户决定。
- 打印次数的动作 `printed` 每次都会增加一次，网络中断时不要自动重发。安卓在系统接单、小票机回报有纸或操作员确认出纸后才请求记次。成功回复是最新单据，详情页显示其中的 `printed` 次数。
- 改商品和客户时带上打开时拿到的 `version`。别人改过就会得到 409 `changed`，重新打开再改。
