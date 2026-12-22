/** 单据种类。和服务器的 rules.py 对应。 */
export type Kind = {
  name: string
  module: 'sale' | 'buy' | 'stock' | 'cash'
  party?: 'customer' | 'supplier'
  priced?: boolean      // 行上有单价
  owe?: boolean         // 有应收或应付
  due?: string          // 合计那一格叫什么
  pay?: string          // 当场收付那一格叫什么
  verb: string          // 保存按钮
  stock?: 1 | -1
}

export const KINDS: Record<string, Kind> = {
  sale: { name: '销售单', module: 'sale', party: 'customer', priced: true, owe: true, due: '应收', pay: '本次收款', verb: '保存销售单', stock: -1 },
  sale_order: { name: '销售订单', module: 'sale', party: 'customer', priced: true, due: '订单金额', pay: '收定金', verb: '保存订单' },
  sale_return: { name: '销售退货单', module: 'sale', party: 'customer', priced: true, owe: true, due: '应退客户', pay: '当场退款', verb: '保存退货单', stock: 1 },
  purchase: { name: '进货单', module: 'buy', party: 'supplier', priced: true, owe: true, due: '应付', pay: '本次付款', verb: '保存进货单', stock: 1 },
  purchase_order: { name: '进货订单', module: 'buy', party: 'supplier', priced: true, due: '订单金额', pay: '付定金', verb: '保存订单' },
  purchase_return: { name: '进货退货单', module: 'buy', party: 'supplier', priced: true, owe: true, due: '供应商应退', pay: '当场收回', verb: '保存退货单', stock: -1 },
  assemble: { name: '组装单', module: 'stock', verb: '保存组装单' },
  disassemble: { name: '拆卸单', module: 'stock', verb: '保存拆卸单' },
  transfer: { name: '调拨单', module: 'stock', verb: '保存调拨单' },
  count: { name: '盘点单', module: 'stock', verb: '保存盘点单' },
  stock_in: { name: '其他入库单', module: 'stock', priced: true, verb: '保存入库单', stock: 1 },
  stock_out: { name: '其他出库单', module: 'stock', verb: '保存出库单', stock: -1 },
  debt: { name: '期初欠款', module: 'cash', verb: '', owe: true },
}

export const CASH: Record<string, { name: string; party?: 'customer' | 'supplier'; sign: 1 | -1 | 0; item?: 'income' | 'expense' }> = {
  receive: { name: '收款单', party: 'customer', sign: 1 },
  refund: { name: '退款给客户', party: 'customer', sign: -1 },
  pay: { name: '付款单', party: 'supplier', sign: -1 },
  pay_back: { name: '供应商退款', party: 'supplier', sign: 1 },
  expense: { name: '费用支出', sign: -1, item: 'expense' },
  income: { name: '其他收入', sign: 1, item: 'income' },
  move: { name: '账户互转', sign: 0 },
  redeem: { name: '储值抵扣', party:'customer', sign:0 },
  purchase_fee: { name: '进货支出', sign:-1 },
  sale_fee: { name: '销售支出', sign:-1 },
  recharge: { name: '客户储值', party: 'customer', sign: 1 },
  pre_in: { name: '期初预收', party: 'customer', sign: 0 },      // 启用前就多付的，不动账户，在客户资料里改
  pre_out: { name: '期初预付', party: 'supplier', sign: 0 },
  offset_in: { name: '退货抵欠款', party: 'customer', sign: 0 },      // 退货单审核时自动记的，没有真的收付钱
  offset_out: { name: '退货抵欠款', party: 'supplier', sign: 0 },
}

export const STATUS: Record<string, [string, string]> = { draft: ['未审核', 'warn'], done: ['已审核', 'ok'], void: ['已作废', 'mute'] }
export const REASONS: Record<string, Record<string, string>> = {
  stock_in: { opening: '期初库存', gift: '供应商赠送', surplus: '盘盈', other: '其他入库' },
  stock_out: { loss: '报损', shortage: '盘亏', gift: '赠送客户', use: '自己用', other: '其他出库' },
}
