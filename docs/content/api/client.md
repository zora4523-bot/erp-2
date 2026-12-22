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

### 企业和账套上下文

使用最新 `GET /api/me` 的回复建立业务页面，后续请求带两个校验头。登录、切换身份、换企业或换账套后丢弃旧查询缓存，重新取 `/api/me`。

| 请求头 | 内容 |
|---|---|
| `X-ERP-Context` | `account.id`、斜线、`company.id`，例如 `123/456` |
| `X-ERP-Book` | `company.generation` 的十进制文本。初始为 `0`，新开、恢复账套和单企业备份恢复都会变化。不能用 `edition` 代替 |

这些头用于检查当前页面是否仍然有效。身份和权限始终取自服务端。带旧上下文的查询、导出和写入返回 409。收到 `context_changed` 或 `book_changed` 时应重新载入并核对当前企业和账套。不要给原请求换一个新代次自动重发。兼容旧客户端时，不带账套头可以读取，只有从未切换过的初始账套允许省略写入头。

### 电脑登录和设备

网页登录页点「手机扫码登录」，调用 `POST /api/qr/start`，浏览器保留仅限配对接口的 Cookie。手机识别配对串，通过 `/api/qr/info` 核对设备和数字，用户允许或取消后调用 `/api/qr/decide`。同一发起端通过 `/api/qr/poll` 领取结果。有效期 90 秒，确认只能消费一次。临时密码和厂商账号不能授权。

云打印盒子仅使用本机生成的设备身份访问 `/api/print/claim` 和 `/api/print/ack`。普通业务请求仍由员工按权限操作。详见[接收端操作说明](/docs/printing/)。

## 手机和电脑 App

App 里的页面不在服务器的地址上：iOS 是 `capacitor://localhost`，安卓是 `https://localhost`。服务器按 `ERP_APP_ORIGINS` 放行这些来源，不返回允许带凭据跨域的响应头。App 自己不带 Cookie，用登录凭证访问接口。

- 每个请求带 `X-ERP-App: ios`（或 `android`），登录时据此把 `token` 放在回复里。收好它，之后每个请求带 `Authorization: Bearer <token>`。退出登录时丢掉它。
- 每个请求带 `X-ERP-Native: <外壳级别>`，见[远程下发](/docs/remote/)。
- 低于 `ERP_MIN_APP_VERSION` 时回复 426 和 `code: upgrade`，`need` 是至少要升到的版本。App 先看有没有能远程下发的新页面，没有才整页提示去应用商店升级。
- 导出的文件、商品图片也用同样的请求头去取，不能直接把接口地址交给图片标签或浏览器下载。
- 面容 ID 登录：登录后 `POST /api/devices`，内容 `{"name": "iPhone"}`，回复 `{"id", "secret"}`。`secret` 只给这一次，App 存进钥匙串。下次刷脸取出来，`POST /api/login/device`，内容 `{"id", "secret"}`，回复和密码登录一样。钥匙作废或不对时回复 401，App 要删掉本机记录、改用密码登录；连错几次和密码一样回复 429。关掉用 `DELETE /api/devices/{id}`，只能关自己的。改密码、被重设密码时，这个账号的设备钥匙全部作废。

这些都由 `apps/web/src/native.ts` 和 `api.ts` 处理好了，页面不用管自己在哪一端。

## Windows 客户端

Windows 客户端用同一批业务接口，只是约定更严。请求由主进程发出，页面拿不到凭证。

1. 开机先调 `GET /api/desktop/capabilities`，不用登录，回复 `{"contract": 1, "minimum": "1.0.0", "features": […]}`。`contract` 不认识或自己低于 `minimum` 就停在升级页。
2. 每个请求带 `X-ERP-App: windows` 和 `X-ERP-Version: X.Y.Z`。低于 `ERP_MIN_WIN_VERSION`、没带或写法不对，回复 426 和 `code: upgrade`。退出登录不受这个限制。
3. 登录、换企业、加入企业的回复里有 `session_epoch` 和 `session_company`。之后每个请求带 `X-ERP-Epoch`，进了企业还要带 `X-ERP-Context` 和 `X-ERP-Book`。对不上回复 409 和 `code: scope_changed`，丢弃旧内容，重新取 `/api/me`。
4. `POST /api/choose`、`POST /api/join` 带 `expected_company`，写明自己以为现在在哪家。另一次切换抢先时回复 409，不会切错。
5. 登录是哪种客户端开的，就只能给哪种客户端用。混用回复 403 和 `code: channel`。

`POST /api/desktop/lookup`，内容 `{"kind": "doc", "key": "…"}`，查没收到回复的那次提交有没有存上，`kind` 还可以是 `cash`、`voucher`、`invoice`。只查本人提交的，不改数据。

| `state` | 意思 |
|---|---|
| `found` | 存上了，附带 `id`、`no`、`status`；`reply` 是用同一份内容再交一次会得到的答复，收银多 `paid`、`points`，储值是收款的 `id` 和 `voucher` |
| `not_found` | 本人能查的范围里没有。请求可能还在路上，不能当成一定没存上 |
| `forbidden` | 有这一笔，但现在的权限看不了。和打开单据详情用同一套判断 |

查到了也要自己比一下内容：没收到回复以后又改过再提交的，存上的是改之前那份，按 409 `repeated` 处理，不能当成这次存上了。

除了从 Excel 导入，Windows 的写入在提交前会再核对一次登录。这时已经切走或退出，就整笔回滚，回复 409 `scope_changed` 或 401。所以收到这两种回复，可以肯定没有存上。导入收下以后会在原来的企业做完。

## 页面版本

网页和 App 的每个请求都带 `X-ERP-Version: <正在用的页面版本>`。服务器在回复头 `X-ERP-Bundle` 里说这个客户端该用哪一版页面（空表示不用换），客户端据此[远程下发](/docs/remote/)。这个回复头只出现在核对过登录（或刚登录、刚换企业）的回复和 426 里，没登录的回复不带；客户端只看 2xx 回复里的。正在用的版本被撤回时，除 `/api/app/` 开头的接口外一律回复 426 和 `code: reload`，客户端换回别的版本。

| 接口 | 用途 |
|---|---|
| `GET /api/app/check?version=` | 不用登录。回复 `{"allowed": true/false}`，App 启动时原生层用它判断这一版是否已撤回 |
| `POST /api/app/report` | 新页面试用失败时报告 `{"version", "reason"}`，带着平常的版本、平台、外壳级别请求头。登录了才计数，不会回复 401 |
| `GET /b/<版本>/<文件>` | 下载某个页面版本的文件，含清单 `bundle.json` 和签名 `bundle.sig`，只发试点和已发布的版本 |

### 安卓后台待办

`GET /api/home/reminders` 使用同一登录凭证和版本号。`scope` 是当前账号和企业编号的组合，`counts` 按首页待办链接统计，只含当前岗位、仓库和本人范围内数量大于零的分类。其中 `/vouchers?status=draft` 对应待审核收付和核销凭证，`/stock/lots` 对应已过期或 30 天内到期的有余量批次。下面是示意回复。

```json
{"scope":"1:2","counts":{"/docs/sale?status=draft":2,"/stock?state=low":1}}
```

系统任务会比对本机登记的身份和分类数量。身份不符、登录失效、企业不可用时停止，页面版本被撤回或太旧时跳过这一次，网络出错则保留上次成功的结果。锁屏通知不包含账号、企业、金额、单号或具体数量。详见[安卓 App](/docs/android/)。

## 软件名称、客服和公告

`GET /api/public/info` 不用登录，返回运营后台“软件配置”里填的五项，都是字符串，没填就是空的：

| 字段 | 内容 | 页面怎么用 |
|---|---|---|
| `app_name` | 软件名称 | 空着时用默认名称 |
| `support_phone` | 客服电话 | 是一个能直接拨的号码时才做成拨号链接，否则只显示文字 |
| `support_note` | 客服说明 | 按文字显示 |
| `notice` | 公告 | 用户关掉后，内容有改动才再出现 |
| `help_url` | 帮助链接 | 只打开不带账号密码的 `https://` 地址 |

这些内容任何人都能看到。读取失败时照常登录和使用，不要拦住用户。

## 范围与导出

`GET /api/balances` 中 `scoped` 表示当前岗位只能看到部分往来。涉及不可见单据的混合收付款只计授权份额，`allocated` 为该部分的净减欠额。对账明细的 `kind=allocated` 不带收付单链接。界面、文件和打印口径见[统计指标](/business/metrics/)。

Excel 导出在同一事务快照中读取。库存导出一次最多 20,000 件，超过上限返回 413。长编号和超过 15 位有效数字的高精度数字按文本保留。

### 首页和库存数量

- `GET /api/home` 的 `ready.docs` 按可查看的销售单判断。进入新的服务端营业日后重取一次正在显示的首页或更多页汇总。没有库存查看权或库存查询仓库交集为空时，不返回 `stock_qty`、`stock_value`，也没有低库存和批次预警。
- `GET /api/products` 以及引用商品的选品、收银、导入预览、套餐明细和展开结果，只有在该仓允许查看库存时才带 `stock`。指定多仓时 `by_warehouse` 只含获准分仓存量。无权时省略现存量，明细的 `stocks` 和 `batches` 为空数组，商品导出省略当前库存列。不能把字段缺失解释为零库存。商品价格和单位仍按各自授权提供。
- 没有 `stock.view` 时按库存筛选商品、批量选品或查盘点单返回 403。库存查询范围为空时 `GET /api/stock` 返回空页，库存导出仅保留表头。保存、修改和处理盘点单前核对该仓的查看与相应操作权限。缺货拒绝仍返回 `code=short` 和涉及的商品编号，范围外不带当前余额。
- 批量停用的列表、预览和执行结果在提示阻止停用的原因时，只披露有权核对的仓库、套餐和未完成单据。没有库存查看权时，省略 `stock`、`all_warehouses_zero`，`nonzero_warehouses` 为空数组。停用条件始终核对所有关联记录。

### 订单履约的库存范围

`GET /api/reports/orders` 先校验报表及对应单据的查看权限，进货还需要成本权限。订单按业务仓筛选，当前库存另取库存查询仓的交集。无库存查看权限时，汇总和每行均省略 `stock`。具备查看权限但所选范围没有可查库存的仓库时，响应顶层返回 `stock_unavailable: true`，为兼容旧版，`stock` 仍为零。此时客户端不展示现存量和缺货提示，`GET /api/export/orders` 也省略库存列。授权范围内实际库存为零时，照常展示零值，不返回该标志。

### 人员和提成方案

- 单据、往来、会员、收付、登记、报表与导出中的人员姓名使用职员和门店范围的交集，包含本人。业务员可以是职员或独立业务员，后者按门店范围判断。已授权单据保留原归属和金额。按不可见人员编号筛选不返回记录，销售及进货人员汇总以空键合并未指定与范围外的记录，明细下钻用相同的空键。

- `/api/commission/plans` 的 `account` 正数为登录职员编号，负数为独立业务员编号，空值表示公司默认。个人方案优先，创建时传 `key`、`basis`、`rate` 和 `effective_from`。同一请求重试返回原方案，修改内容须用新编号。停用使用方案编号和最新 `rev`。
- `/api/reports/commission` 与 `/api/export/commission` 共用 `by=salesman` 或 `by=maker`、`view=summary` 或 `view=detail` 和日期、仓库、人员筛选。制单按受托制单人归属，退货按原销售单的人员和生效日期冲回。制单人只能是登录职员。选业务员可用 `/api/salespeople` 和 `/api/members`，同名时按编号及身份区分。
- 查看报表要有销售单和报表查看权限，维护方案需要设置权限、成本权限、全部仓库和完整数据范围。人员范围按本人、职员和门店授权过滤。对不可见人员不返回姓名或个人提成，隐藏操作人时其编号及姓名可为空。无成本权限时，毛利提成的 `commission_masked` 为真，金额字段省略。
- 维护客户等级价、商品套餐或批量操作需要完整数据范围和对应业务权限。受限岗位可按授权查询 `/api/customer-prices/applicable`，有销售开单及查看权限时可查在售套餐，空仓库授权时拒绝。

### 关联单据和收付

- `GET /api/docs/{ref}` 对不可查的原单将 `src`、`src_no` 和 `src_type` 置空。需要改动该原单的审核、反审核、作废及草稿修改按当前权限判断，参考 `can` 返回的操作。无 `cash.view` 时，`money` 为空数组。可见单据的已结金额、未结金额和定金抵扣仍按单据权限提供。
- 零售退货小票的 `src` 和 `src_no` 同样可为空。按原单号搜索和导出使用相同的原单经手人范围。
- `GET /api/cash` 和 `GET /api/cash/{ref}` 的 `attached` 指明是否随货单收付。货单不可见时，`doc` 和详情的 `doc_no` 为空。详情 `can_change` 告知是否具备登记权限且满足经手人条件，具体操作仍取决于收付类型、状态、来源和审核权限。作废、解除核销及使用该款余款核销都重新校验。公共客户允许按可见金额收付，核销明细、未结清单据和对账单隐藏无权查阅的货单号及商品。

### 余款分配版本

`GET /api/cash/{ref}` 的 `allocation_version` 是这笔收付款的分配版本。调用 `POST /api/cash/{ref}/settle`、`/release`、`/void` 时，在 JSON 请求体带上打开详情时看到的版本。每次分配、取消核销、单据冲回、核销凭证审核和反审核都会推进相应款项的版本。发生冲突时返回 409 `changed`，重新打开详情核对，不能用新版本自动重试。

未传版本的旧客户端仍能使用。连续两次对同一笔款手工提交相同的单据与金额时，第二次将提示核对。要再次追加相同的分配，必须带当前版本。旧客户端无法辨别隔着其他操作的过期请求，避免离线重放。

## 数字和日期

- 金额、单价、数量都用字符串，例如 `"12.5"`。金额最多 2 位小数。单价默认 4 位、数量默认 6 位，按 `price_decimals`、`qty_decimals` 分别配置，最高 8 位。旧草稿和原单剩余数量可能超过新设置的精度，原值回传。资料价先按单位换算，再按当前精度舍入。等级价规则和折扣支持最多四位，`tier_price` 中的 `price` 和 `rate` 一起回传，不能用展示的 `net` 覆盖单价或重复舍入。不要用浮点数计算。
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
- 退货和订单转单要带 `src`（原单）和每行的 `src_line`（原单第几行）。先用 `GET /api/docs/{原单}/turn?to=sale_return` 取出还能退的行。同一来源行可按仓库、批次拆成多行，不得超出剩余可转数。原单有欠款时先抵欠款，审核时重新核算可实退上限。
- 修改草稿时每行带 `previous`，值为草稿原行号 `n`。同一单品多行不同价或税率时，移行和删行后依然按原行匹配。新增行不填。税率框清空表示显式提交 `0`，省略税率表示沿用预设。

审核、反审核、作废都用 `POST /api/docs/{编号}/act`，内容 `{"do": "approve"}`，`do` 还可以是 `unapprove`、`void`，订单还有 `close` 终止和 `reopen` 恢复。

### 零售和积分

- 收银用 `POST /api/retail/checkout`，带同一客户、仓库、商品和实收金额。扫码添加的套餐应保留 `kits` 中的版本、套数、价格类型及连续行范围。
- 查询小票用 `GET /api/retail/tickets`，按商品查看时加 `detail=true`。普通单据详情返回 `ticket_kind` 时，按 `can.retail_return` 和 `can.exchange` 显示专用入口。
- 原单退款先提交 `POST /api/retail/return/preview`，带原单编号、行号和本次退货数量。确认金额、退款账户和积分后再提交 `POST /api/retail/return`。同一份退款重试要沿用原来的 `key`。
- 用 `GET /api/retail/points/{客户编号}` 核对可用积分，使用 `POST /api/exchanges` 保存兑换，状态操作走 `POST /api/exchanges/{编号}/act`。兑换单与零售小票的状态限制见[收银、退货和对账](/business/retail/)。

### 追溯、退款与会员流水

- `POST /api/retail/checkout`、`/api/retail/return/preview`、`/api/retail/return` 和 `/api/exchanges` 的每行都可传批次 `batch`、串码数组 `serials` 和副数量 `secondary`。无追溯要求的普通行可省略。按商品设置校验批次、串码数量和副数量。退货须匹配原小票行，仅能退剩余的串码和副数量。预览与提交应使用同一组行。
- 收银采用账套税价与精度设置。退款按原行尚余的净额、税额和积分分摊，最后一次结清尾差。预览返回 `paid`、`paid_fund`、`points` 和按请求行排序的 `amounts`。提交时重新核对并锁定原单。
- `GET /api/wallet/{ref}` 可用 `kind=points` 或 `kind=balance`、`direction=in` 或 `direction=out`、`type`、`employee`、`q`、`since`、`until` 组合查询，按 `page`、`size` 翻页。`type=stock_out` 用于兑换出库，另有 `sale`、`sale_return` 和 `recharge`。受限岗位的明细省略逐笔余额 `balance` 和 `score`，客户端应保留空白。

## 出错时

回复里一定有 `error`，是可以直接给用户看的中文。有的还带 `code` 或 `field`，供程序判断。

| 状态 | 什么意思 | 常见的 `code` |
|---|---|---|
| 401 | 没登录、登录过期，或手机号密码不对 | |
| 402 | 企业到期，或账号数用完 | `expired`、`seats` |
| 403 | 没有权限、员工已停用、企业已暂停，或请求来源不对 | `disabled`、`frozen`、`channel` |
| 404 | 不存在。别家企业的东西也一律回复不存在 | |
| 409 | 和现有数据冲突：库存不够、低于最低售价、已经结账、同一编号内容不同、资料被别人改过、还没选企业 | `short`、`low`、`repeated`、`changed`、`choose`、`book_changed`、`context_changed`、`scope_changed` |
| 422 | 填得不对，`field` 指出是哪一项 | |
| 426 | 页面版本太旧，`need` 是至少要升到的版本；或者正在用的页面版本已撤回 | `upgrade`、`reload` |
| 429 | 密码输错太多次，10 分钟后再试 | |
| 503 | 服务器正忙，请稍后重试 | `retry` |

## 账户资料

`PUT /api/funds/{ref}` 省略 `active` 时保留当前状态。业务范围受限的设置岗只能更改所授权账户的名称、编号和备注。保存时省略 `opening` 和 `opening_date`，不得更改默认值或启停。新建、删除和调账需完整业务范围。

## 断网和重试

货单、零售结账和收付款须复用提交人、操作编号和原请求体。升级后可原样重试升级前的请求。添入新字段、更改行内容或换人提交均须核对原单。

提交时由服务器从登录会话确定企业和业务库。搬库或切主期间收到 503 时保留原请求键。若企业做过按时间点恢复，先由业务负责人核对恢复点之后的单据和收付款，再决定补录。

- 查询可以放心重试。
- 开单、收付款带着同一个 `key` 重试。服务端按企业和请求键去重，核对内容并提交确认写入后返回原单，不会开出两张。内容改过再用同一个 `key` 提交会得到 409 `repeated`。
- 审核、反审核、作废、终止也可以重试。单据已经是要的状态时，服务器直接回复成功，不会做两次。
- 网页遇到 503 `retry` 或网络中断时，只自动重试上面这几种请求。改资料、改设置这类请求交给用户决定。
- 打印次数的动作 `printed` 每次都会增加一次，网络中断时不要自动重发。安卓在系统接单、小票机回报有纸或操作员确认出纸后才请求记次。成功回复是最新单据，详情页显示其中的 `printed` 次数。
- 改商品和客户时带上打开时拿到的 `version`。别人改过就会得到 409 `changed`，重新打开再改。
