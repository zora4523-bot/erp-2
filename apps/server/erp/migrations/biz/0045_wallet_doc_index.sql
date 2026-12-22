-- 删单据时要确认没有储值流水还指着它。没有这个索引，单企业恢复和注销每删一张单都要把整张表扫一遍：
-- 4 万张单、4 万条储值流水实测 74 秒，加上以后 6 秒
CREATE INDEX wallet_doc ON wallet_move(company, doc) WHERE doc IS NOT NULL;
