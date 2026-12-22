-- 早期零售版本只有小票记录积分。升级时补录已生效的积分和原行分摊，
-- 供会员流水、按原单退货和冲销共用。不重做货单，不改变储值和资金。
LOCK TABLE retail_ticket, wallet_move IN SHARE ROW EXCLUSIVE MODE;

CREATE TEMP TABLE old_points ON COMMIT DROP AS
SELECT t.company,t.edition,t.doc,t.party,t.kind,t.points,t.line_points,
       d.maker,d.date,coalesce(d.approved_at,d.created_at) AS at,d.party AS customer,d.type
FROM retail_ticket t JOIN doc d ON (d.company,d.edition,d.id)=(t.company,t.edition,t.doc)
WHERE NOT t.native AND d.status='done';

DO $$
BEGIN
 IF EXISTS (
   SELECT 1 FROM old_points t
   WHERE CASE WHEN t.kind='exchange' THEN t.type<>'stock_out'
     ELSE t.type<>t.kind OR t.party IS DISTINCT FROM t.customer
       OR (SELECT count(*)<>cardinality(t.line_points)
             OR bool_or(t.line_points[l.n] IS NULL)
             OR sum(t.line_points[l.n]) IS DISTINCT FROM t.points
           FROM doc_line l WHERE (l.company,l.edition,l.doc)=(t.company,t.edition,t.doc))
     END
 ) THEN
    RAISE EXCEPTION '历史小票与原单或积分分摊不符，请核对后重试';
 END IF;
END $$;

UPDATE doc d SET points=t.points FROM old_points t
 WHERE (d.company,d.edition,d.id)=(t.company,t.edition,t.doc) AND t.kind<>'exchange' AND t.points<>0;
UPDATE doc_line l SET points=t.line_points[l.n] FROM old_points t
 WHERE (l.company,l.edition,l.doc)=(t.company,t.edition,t.doc) AND t.kind<>'exchange' AND t.line_points[l.n]<>0;

-- 在现有流水末尾结转。沿用迁库后的号段，分别延续各账套、客户的储值和积分。
WITH opening AS MATERIALIZED (
 SELECT c.*,coalesce(m.balance,0) AS balance,coalesce(m.score,0) AS score
 FROM (SELECT DISTINCT company,edition,party FROM old_points WHERE points<>0) c
 LEFT JOIN LATERAL (
    SELECT balance,score FROM wallet_move w
    WHERE (w.company,w.edition,w.party)=(c.company,c.edition,c.party)
    ORDER BY id DESC LIMIT 1
 ) m ON true
), entries AS MATERIALIZED (
 SELECT nextval('id_seq')+e.id_shift AS id,t.*
 FROM old_points t JOIN tenant e ON e.id=t.company
 WHERE t.points<>0 ORDER BY t.company,t.edition,t.party,t.at,t.doc
)
INSERT INTO wallet_move(company,edition,id,party,date,at,delta,points,balance,score,doc,maker,note)
 SELECT company,edition,id,party,date,at,0,points,balance,
        score+sum(points) OVER (PARTITION BY company,edition,party ORDER BY id),
        doc,maker,'历史零售积分'
 FROM entries JOIN opening USING (company,edition,party);

-- 作废单没有有效积分，草稿兑换留给后续审核。以后产生的所有小票均使用会员流水。
UPDATE retail_ticket SET native=true WHERE NOT native;
ALTER TABLE retail_ticket ADD CONSTRAINT ticket_in_wallet CHECK (native);
