"""订单文字辅助。批量查候选，按名称、拼音、编号和条码排序。结果不落单。"""

import re
import unicodedata
from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from .auth import route
from .db import Work
from .rules import Stop

router = APIRouter(prefix="/api")
DIGITS = dict(zip("一二三四五六七八九两", (1, 2, 3, 4, 5, 6, 7, 8, 9, 2)))
QUANTITY = r"([0-9]{1,9}(?:\.[0-9]{1,8})?|[一二三四五六七八九两]?十[一二三四五六七八九]?|[一二三四五六七八九两])"
END = re.compile(r"^(.+?)\s*(?:[xX*×:]\s*)?(?<![\d.])" + QUANTITY + r"\s*([^\d\s]{0,6})$")
START = re.compile(r"^" + QUANTITY + r"\s*(箱|盒|瓶|包|斤|件|袋|个|公斤|台|只|套|支|双|条|打|米)\s*(.+)$")


def quantity(text):
    if "十" in text:
        tens, ones = text.split("十")
        return Decimal(DIGITS.get(tens, 1) * 10 + DIGITS.get(ones, 0))
    return Decimal(DIGITS.get(text, text))


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


def parse(line):
    raw = unicodedata.normalize("NFKC", line).strip()
    if len(raw) > 140:
        raise Stop(422, "请把较长的订货文字拆成多行，每行一种商品")
    term, amount, unit = raw, "1", ""
    end = END.fullmatch(raw)
    start = START.fullmatch(raw)
    if end and (not start or re.search(r"[\s×*:xX]\s*" + QUANTITY + r"\s*[^\d\s]{0,6}$", raw)):
        head, value, suffix = end.groups()
        if suffix or not head[-1].isascii() or " " in raw or any(c in raw for c in "×*:xX"):
            term, amount, unit = head, value, suffix
    elif start:
        amount, unit, term = start.groups()
    return dict(text=raw, query=term.strip(), qty=quantity(amount), unit=unit)


def norm(term):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", term)).casefold()


def grams(text):
    return set(text) | {text[i : i + 2] for i in range(len(text) - 1)}


def option(p, unit=""):
    return dict(
        id=p["id"],
        name=p["name"],
        code=p["code"],
        spec=p["spec"],
        unit=unit or p["sale_unit"] or p["unit"],
        units=[p["unit"], *(u["name"] for u in p["units"])],
    )


def match(lines, candidates):
    """一次建立本次请求的精确索引。只为仍未匹配的行准备相似度计算。"""
    wanted = {norm(r[k]) for r in lines for k in ("text", "query")}
    exact = {}
    for p in candidates:
        keys = {norm(k): "" for k in (p["name"], p["code"], p["name"] + p["spec"]) if k}
        if p["barcode"]:
            keys[norm(p["barcode"])] = p["unit"]
        for u in p["units"]:
            if u["barcode"]:
                keys[norm(u["barcode"])] = u["name"]
        for key in wanted.intersection(keys):
            exact.setdefault(key, []).append((p, keys[key]))

    fuzzy = None
    for row in lines:
        term, raw = norm(row["query"]), norm(row["text"])
        # 型号、品名和条码可能以数字结尾，整行命中优先，不切掉末尾数字。
        hits = exact.get(raw) or exact.get(term)
        if hits:
            whole = raw in exact
            if whole:
                row.update(query=row["text"], qty=Decimal(1), unit="")
            chosen = [option(p, unit or row["unit"]) for p, unit in hits[:5]]
            best = chosen[0]
            ambiguous = whole and raw != term and term in exact
            valid = best["unit"] in best["units"] and (not row["unit"] or row["unit"] == best["unit"])
            state = "exact" if len(hits) == 1 and valid and not ambiguous else "similar"
            row.update(state=state, unit=best["unit"], options=chosen)
            continue
        if fuzzy is None:
            fuzzy = [(p, name, grams(name), norm(p["pinyin"])) for p in candidates if (name := norm(p["name"]))]
        tokens = grams(term)
        top = []
        for p, name, keys, pinyin in fuzzy:
            score = 2 * len(tokens & keys) / (len(tokens) + len(keys))
            if term and (term in name or term == pinyin):
                score = max(score, 0.82)
            if score >= 0.49:
                top.append((score, p))
        top.sort(key=lambda r: (-r[0], r[1]["id"]))
        # 同样的字符集合未必是同一个商品；相似候选一律要经手选。
        row.update(state="similar" if top else "none", options=[option(p, row["unit"]) for _, p in top[:5]])
    return lines


@route(router, "POST", "/recognize", "sale.edit")
async def recognize(w: Work, body: TextIn):
    if not w.settings.get("smart_entry", True):
        raise Stop(403, "本企业未开启文字开单")
    lines = [parse(x) for x in re.split(r"[,，;；、\n]+", body.text) if x.strip()]
    if not 1 <= len(lines) <= 50 or any(len(x["query"]) > 100 for x in lines):
        raise Stop(422, "请一次提供 1 到 50 行订货文字，商品名不超过 100 字")
    terms = sorted(
        {case for x in lines for key in ("query", "text") for case in (x[key], x[key].upper(), x[key].lower()) if case}
    )
    # 首字和末字各取一次，错一个字仍能找到。限制候选数量，过多时交给人工搜索。
    ends = sorted({t[i] for t in terms for i in (0, -1) if t})
    candidates = await w.db.fetch(
        """WITH picks AS (
        SELECT p.id,p.name,p.spec,p.code,p.unit,p.pinyin,p.sale_unit,p.barcode,
          (p.name=ANY($1) OR p.code=ANY($1) OR p.barcode=ANY($1) OR p.id IN
              (SELECT product FROM product_unit WHERE barcode=ANY($1))) AS precise
        FROM product p WHERE active)
        SELECT x.*,coalesce((SELECT json_agg(json_build_object('name',u.name,'barcode',u.barcode)) FROM product_unit u
            WHERE u.product=x.id),'[]') AS units FROM (
            SELECT * FROM picks WHERE precise OR left(name,1)=ANY($2) OR right(name,1)=ANY($2) OR pinyin=ANY($3)
            ORDER BY precise DESC,id DESC LIMIT 1200) x""",
        terms,
        ends,
        [t.upper() for t in terms],
    )
    return {"rows": match(lines, candidates), "limited": len(candidates) == 1200}
