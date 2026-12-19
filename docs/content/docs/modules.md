---
title: "开源组件与自有模块"
description: "复用交易与凭证的标准流程。把企业隔离、业务约束、角色体验和外部服务留在独立模块。"
weight: 30
type: docs
---

## 复用表

| 业务问题 | 优先使用 | 项目自己负责 |
|---|---|---|
| 商品、计量和报价 | `product`、`uom`、价目表和税种 | 多码冲突、最小计量、价格授权、成交快照及改价审批 |
| 销售与采购 | `sale_management`、`sale_stock`、`purchase_stock` | 快捷开单、部分终止、退款差异、从原单生成退单 |
| 库存 | `stock`、`stock_account`、`product_expiry` | 范围预留、在途、禁止负库存、批次约束与并发复核 |
| 应收应付 | `account`、`l10n_cn` | 客户期初、账户权限、多笔核销、渠道回执、中国税务与报表适配 |
| 交付与报表 | QWeb、列表和透视表 | 受控模板、过滤敏感字段、期间口径、打印与补打 |
| 扩展业态 | `mrp`、`point_of_sale`、会员及促销组件 | 按客户样本另验工单、物料、交班、积分与组合促销。首期关闭 |

[Odoo 社区版源码](https://github.com/odoo/odoo/tree/cf007e941583afe66c07b11733ab2f18f2938746)是安装来源。实验不使用企业版。中国科目模板的装载不能证明已支持数电票、税务申报或本地全部报表。

## 四个 OCA 组件

对照固定提交的 `__manifest__.py` 记录。实际授权仍需核对对应代码和第三方文件。

| 模块及版本 | 清单许可 | 作用与适用边界 |
|---|---|---|
| [stock_no_negative 19.0.1.0.1](https://github.com/OCA/stock-logistics-workflow/tree/e3cab0003d9338e4318f4e8d61936b293d0099b7/stock_no_negative) | AGPL-3 | 拦截部分负库存情形。抢最后一件时还要在同一事务复查足额预留 |
| [queue_job 19.0.2.7.0](https://github.com/OCA/queue/tree/6d4d61c1824ce718c64d8f5cb4ebcb06888904e4/queue_job) | LGPL-3 | 后台可重试任务。任务完成后队列键可重新使用，不能用作永久交易凭证 |
| [auditlog 19.0.2.0.2](https://github.com/OCA/server-tools/tree/a55c1274e9f8bbf8c8b00efb688b1850c02fe1e6/auditlog) | AGPL-3 | 模型级日志补充。业务理由、批准人和关键差异另记，敏感值须过滤 |
| [report_xlsx 19.0.1.0.4](https://github.com/OCA/reporting-engine/tree/8f62a3d52835a88cdb0256660dcd916a7662fe99/report_xlsx) | AGPL-3 | 工作簿渲染。查询、下载时授权与可执行公式过滤由报表层负责 |

仓库中的上游锁位于 `tests/odoo/sources.json`。当前隔离脚本提取四个仓库，账套 A 装载其中的防负库存与队列模块。日志和工作簿仍需在产品集成时验收。

## 自有模块依赖

| 目录 | 边界 | 先实现的测试 |
|---|---|---|
| `addons/merchant_core` | 独立业务插件起点，其他商户插件首先依赖它 | 同一企业成员能绑定已允许门店，未授权者不能读写范围 |
| `apps/control` | 企业生命周期和订阅编排 | 开通工单中途失败时不开放业务入口，重复回调不延长两次权益 |
| `apps/agent_worker` | 工具注册、对象范围与预算 | 业务契约变化后仍只有四个工具，委托凭据不可确认 |
| `apps/desktop` 与 `apps/mobile` | 独立客户端约束和共享业务状态 | 结果冲突时查询原请求，禁止自动创建第二份业务单 |
| `reference` | 契约、成本与接管的顺序行为样例 | 反例先于实现。业务模块不可把这些模拟授权对象直接作为生产实现 |

后续在 `addons` 里按依赖顺序新增 `merchant_trade`、`merchant_stock`、`merchant_cash`、`merchant_reports` 与接口适配器。跨模块动作由业务服务编排。报表只读，严禁直接写库存余额。每项新扩展要求迁移测试和退出路径。外部登录、支付、推送、签名和推理均经适配器替换。
