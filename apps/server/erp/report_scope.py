"""单据和报表共用的行仓、受托制单归属和人员范围。"""
LINE_WAREHOUSE = "coalesce(l.warehouse, d.warehouse)"
DOC_MAKER = "coalesce(d.prepared_by, d.maker)"

# 对齐 auth.visible_employee。本人始终可见，其他职员受职员和门店交集限制。
# 独立业务员的负编号与职员不重合，其门店范围由 salesperson 的 RLS 保证。
MEMBERS = """(SELECT account, name, active FROM member
    WHERE account = nullif(current_setting('app.employee', true), '')::bigint
       OR ((permitted('employees') IS NULL OR account = ANY(permitted('employees')))
       AND (permitted('stores') IS NULL OR store = ANY(permitted('stores')))))"""
SALES_STAFF = f"""(SELECT * FROM {MEMBERS} employee
    UNION ALL SELECT id, name, active FROM salesperson)"""


# 查询和单据详情共用经手范围。报表不能因为单据新增了人员字段而自动扩大可见范围。
HANDLER_FIELDS = ("maker", "prepared_by", "salesman")
DOC_HANDLERS = ", ".join(f"d.{field}" for field in HANDLER_FIELDS)


def mine(w, d) -> bool:
    return not w.own or any(w.account == d.get(field) for field in HANDLER_FIELDS)


def person_filter(args, column, account, *, sales=False):
    """单据、报表与导出只按授权名单筛选，常量子查询不按明细逐行取人。"""
    staff = SALES_STAFF if sales else MEMBERS
    ref = args(account)
    return f"{column}={ref} AND EXISTS (SELECT FROM {staff} person WHERE person.account={ref})"
