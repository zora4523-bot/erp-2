-- 随单收付、定金、储值抵扣和购销支出沿用原单范围，避免隐藏原单后只剩下一侧的收付款。
CREATE POLICY linked_document ON cash AS RESTRICTIVE USING (
    doc IS NULL OR permitted('active') IS NULL OR EXISTS (SELECT 1 FROM doc d WHERE d.id=cash.doc)
);
