"""把整套价格授权限定在销售单上的指定子件，不把分摊价当作商品的历史成交价。"""
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from . import engine
from .db import Work
from .rules import Stop


class KitGroup(BaseModel):
    kit: int = Field(gt=0)
    version: int = Field(gt=0)
    sets: Decimal = Field(gt=0, max_digits=15, decimal_places=6)
    price_type: Literal["trade", "retail"]
    first_line: int = Field(ge=1, le=500)
    last_line: int = Field(ge=1, le=500)


async def validate(w: Work, b) -> dict[int, tuple[str, str]]:
    """按当前套餐重新展开，核对顺序、数量、成交价及单位。返回服务端核对的行备注和统计分组名。"""
    if not b.kits:
        return {}
    from .product_kits import allocate_kit_lines, need_expand, _fetch_items

    if b.type != "sale" or b.src:
        raise Stop(422, "商品套餐只用于直接销售和零售收银")
    need_expand(w, b.warehouse)
    await engine.lock_party(w, b.party)
    ids = sorted({g.kit for g in b.kits})
    cards = {r["id"]: r for r in await w.db.fetch(
        """SELECT k.* FROM product_kit k WHERE k.id=ANY($1)
           AND NOT EXISTS (SELECT 1 FROM product_kit_item i LEFT JOIN product p ON p.id=i.product
                           WHERE i.kit=k.id AND p.id IS NULL) ORDER BY k.id FOR SHARE OF k""", ids)}
    items = await _fetch_items(w, ids, b.warehouse)
    notes = {}
    for group in b.kits:
        kit = cards.get(group.kit)
        children = items.get(group.kit, [])
        if not kit or not children:
            raise Stop(404, "商品套餐不存在或不可用")
        if kit["version"] != group.version:
            raise Stop(409, "套餐已被修改，请重新选择", code="stale")
        if group.last_line > len(b.lines) or group.last_line - group.first_line + 1 != len(children):
            raise Stop(422, "请保留完整的套餐组成，或整套移除")
        expected, _, _, _ = allocate_kit_lines(
            kit, children, price_type=group.price_type, sets=group.sets, allow_low=w.can("price.low"))
        for n, item in enumerate(expected, group.first_line):
            x = b.lines[n - 1]
            if n in notes or x.src_line is not None or getattr(x, "warehouse", None) not in (None, b.warehouse):
                raise Stop(422, "同一套餐的商品行不能重叠、引用原单或分仓")
            if (x.product, x.unit, x.qty, x.price, x.rate, x.gift) != (
                    item.product, item.unit, item.qty, item.price, item.rate, item.gift):
                raise Stop(409, "套餐组成或分摊价格已变化，请重新选择整个套餐", code="stale")
            label = kit["name"]
            if len(label) > 60:
                suffix = f"…#{kit['id']}"
                label = label[:60-len(suffix)] + suffix
            notes[n] = item.note, label
    return notes


async def save(w: Work, ref: int, groups: list[KitGroup], *, replacing=False):
    if replacing:
        await w.db.execute("DELETE FROM doc_kit WHERE doc=$1", ref)
    if groups:
        await w.db.executemany("""INSERT INTO doc_kit(company,doc,kit,version,sets,price_type,first_line,last_line)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
            [(w.company, ref, g.kit, g.version, g.sets, g.price_type, g.first_line, g.last_line) for g in groups])


async def saved(w: Work, ref: int):
    return [dict(r) for r in await w.db.fetch("""SELECT kit,version,sets,price_type,first_line,last_line
        FROM doc_kit WHERE doc=$1 ORDER BY first_line""", ref)]
