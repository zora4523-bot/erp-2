"""单仓单据用表头仓库，支持分行选仓时按每一行的实际仓库筛选。"""
from .docs import LineIn

LINE_WAREHOUSE = "coalesce(l.warehouse, d.warehouse)" if "warehouse" in LineIn.model_fields else "d.warehouse"
