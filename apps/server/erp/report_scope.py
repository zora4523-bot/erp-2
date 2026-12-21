"""按当前货单模型选择实际仓库、制单归属和可见人员。字段和表名均来自程序常量。"""
from .docs import DocIn, LineIn

LINE_WAREHOUSE = "coalesce(l.warehouse, d.warehouse)" if "warehouse" in LineIn.model_fields else "d.warehouse"

# 支持委托制单时，制单人负责业绩，实际操作人仍有经手记录。独立业务员沿用负编号。
_HAS_PREPARER = "prepared_by" in DocIn.model_fields
DOC_MAKER = "coalesce(d.prepared_by, d.maker)" if _HAS_PREPARER else "d.maker"
SALES_STAFF = ("(SELECT account, name, active FROM member UNION ALL SELECT id, name, active FROM salesperson)"
               if _HAS_PREPARER else "member")
