-- 原系统的 YYMMDD 编号已发出的流水下限也要保留，包括恢复过备份后预留的编号。
-- 每个可见前缀只保留一行计数，不扫描历史单据。
INSERT INTO counter (company,name,day,n)
 SELECT c.company, 'code:'||c.name||':'||k.prefix||to_char(c.day, 'YYMMDD'), DATE '1900-01-01', max(c.n)
 FROM counter c JOIN (VALUES
    ('sale','XS'),
    ('sale_return','XT'),
    ('sale_order','XD'),
    ('purchase','JH'),
    ('purchase_return','JT'),
    ('purchase_order','JD'),
    ('stock_in','QR'),
    ('stock_out','QC'),
    ('transfer','DB'),
    ('assemble','ZZ'),
    ('disassemble','CX'),
    ('count','PD'),
    ('debt','QK'),
    ('recharge','CZ'),
    ('redeem','DK'),
    ('purchase_fee','JC'),
    ('sale_fee','XC'),
    ('receive','SK'),
    ('refund','TK'),
    ('pay','FK'),
    ('pay_back','GT'),
    ('income','SR'),
    ('expense','ZC'),
    ('move','ZZ'),
    ('pre_in','YS'),
    ('pre_out','YF'),
    ('offset_in','DX'),
    ('offset_out','DJ')
 ) AS k(name,prefix) ON k.name=c.name GROUP BY 1,2;
