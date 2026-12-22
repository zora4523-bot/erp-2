"""文件归属随单据写入同一事务。已有附件可留在原单，不能挪用到另一个单据。"""

from .rules import Stop


async def link(w, refs, purpose, parent):
    if not refs:
        return
    files = await w.db.fetch(
        """
        UPDATE file SET parent=$1
        WHERE id=ANY($2::bigint[]) AND purpose=$3 AND book=$4
          AND (parent=$1 OR (parent IS NULL AND maker=$5)) RETURNING id
        """,
        parent,
        refs,
        purpose,
        w.me["edition"],
        w.account,
    )
    if len(files) != len(refs):
        raise Stop(422, "请上传本单的有效附件，不能重复添加")


async def check_read(w, ref, file):
    if not file["purpose"]:
        return
    if file["book"] != w.me["edition"]:
        raise Stop(404, "图片不存在")
    if file["parent"] is None:
        if w.account != file["maker"]:
            raise Stop(404, "图片不存在")
        w.need(file["purpose"] + ".edit")
        return
    if file["purpose"] == "cash":
        from .vouchers import get

        w.need("cash.view")
        d = await get(w, file["parent"])
    else:
        from .docs import detail

        d = await detail(w, file["parent"])
    if ref not in d["attachments"]:
        raise Stop(404, "图片不存在")
