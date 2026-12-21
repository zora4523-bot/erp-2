-- 业务库：很多家企业合用，每行都带企业编号 company，由数据库挡住互相看数据
-- 金额 2 位小数，单价 4 位，数量 6 位。总位数故意留得很宽：程序已经限制了每次能填多大，乘出来的结果一定放得下，
-- 不会有人靠“数字太大”的报错一点点试出进价
CREATE SEQUENCE id_seq START 1001;      -- 全库共用一个发号器。以后加第二个业务库，从一个很大的数开始，搬家不撞号

CREATE TABLE tenant(
  id         bigint PRIMARY KEY,
  name       text NOT NULL,
  seats      int  NOT NULL,
  expires    date NOT NULL,
  frozen     boolean NOT NULL DEFAULT false,
  settings   jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE member(
  company    bigint NOT NULL REFERENCES tenant,
  account    bigint NOT NULL,
  name       text NOT NULL,
  phone      text NOT NULL,
  role       text NOT NULL,
  perms      text[] NOT NULL DEFAULT '{}',
  see_cost   boolean NOT NULL DEFAULT false,        -- 能不能看进价、成本和利润
  own_only   boolean NOT NULL DEFAULT false,        -- 只看自己经手的单和客户
  warehouses bigint[],                              -- 能用哪些仓库，空着表示全部
  active     boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, account)
);

CREATE TABLE warehouse(
  company    bigint NOT NULL REFERENCES tenant,
  id         bigint NOT NULL DEFAULT nextval('id_seq'),
  name       text NOT NULL,
  phone      text NOT NULL DEFAULT '',
  address    text NOT NULL DEFAULT '',
  is_default boolean NOT NULL DEFAULT false,
  active     boolean NOT NULL DEFAULT true,
  PRIMARY KEY (company, id),
  UNIQUE (company, name)
);

CREATE TABLE category(
  company bigint NOT NULL REFERENCES tenant,
  id      bigint NOT NULL DEFAULT nextval('id_seq'),
  name    text NOT NULL,
  sort    int NOT NULL DEFAULT 0,
  PRIMARY KEY (company, id),
  UNIQUE (company, name)
);

CREATE TABLE product(
  company      bigint NOT NULL REFERENCES tenant,
  id           bigint NOT NULL DEFAULT nextval('id_seq'),
  code         text NOT NULL,
  name         text NOT NULL,
  spec         text NOT NULL DEFAULT '',
  category     bigint,
  brand        text NOT NULL DEFAULT '',
  unit         text NOT NULL DEFAULT '个',                        -- 基本单位，库存和成本都按它算
  barcode      text NOT NULL DEFAULT '',
  buy_price    numeric(40,4) NOT NULL DEFAULT 0 CHECK (buy_price >= 0),
  trade_price  numeric(40,4) NOT NULL DEFAULT 0 CHECK (trade_price >= 0),    -- 批发价
  retail_price numeric(40,4) NOT NULL DEFAULT 0 CHECK (retail_price >= 0),   -- 零售价
  min_price    numeric(40,4) NOT NULL DEFAULT 0 CHECK (min_price >= 0),      -- 最低售价，0 表示不限
  low_stock    numeric(40,6) NOT NULL DEFAULT 0 CHECK (low_stock >= 0),      -- 少于它就提醒，0 表示不提醒
  image        bigint,
  note         text NOT NULL DEFAULT '',
  pinyin       text NOT NULL DEFAULT '',                          -- 拼音首字母，方便快速查
  active       boolean NOT NULL DEFAULT true,
  version      int NOT NULL DEFAULT 1,                            -- 改一次加 1，两个人同时改时后保存的会被拦下
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, id),
  UNIQUE (company, code),
  FOREIGN KEY (company, category) REFERENCES category(company, id)
);
CREATE UNIQUE INDEX ON product(company, barcode) WHERE barcode <> '';

-- 大单位，例如 1 箱 = 12 瓶。价格填 0 表示按倍数算
CREATE TABLE product_unit(
  company      bigint NOT NULL,
  product      bigint NOT NULL,
  name         text NOT NULL,
  factor       numeric(40,6) NOT NULL CHECK (factor > 0),
  barcode      text NOT NULL DEFAULT '',
  buy_price    numeric(40,4) NOT NULL DEFAULT 0 CHECK (buy_price >= 0),
  trade_price  numeric(40,4) NOT NULL DEFAULT 0 CHECK (trade_price >= 0),
  retail_price numeric(40,4) NOT NULL DEFAULT 0 CHECK (retail_price >= 0),
  PRIMARY KEY (company, product, name),
  FOREIGN KEY (company, product) REFERENCES product(company, id)
);
CREATE UNIQUE INDEX ON product_unit(company, barcode) WHERE barcode <> '';

-- 每个商品全公司合在一起算移动平均成本：单位成本 = value / qty
CREATE TABLE product_cost(
  company bigint NOT NULL,
  product bigint NOT NULL,
  qty     numeric(40,6) NOT NULL DEFAULT 0,
  value   numeric(40,2) NOT NULL DEFAULT 0,
  last    numeric(40,6) NOT NULL DEFAULT 0,       -- 最近一次进价，没库存时用它
  PRIMARY KEY (company, product),
  FOREIGN KEY (company, product) REFERENCES product(company, id)
);

CREATE TABLE stock(
  company   bigint NOT NULL,
  warehouse bigint NOT NULL,
  product   bigint NOT NULL,
  qty       numeric(40,6) NOT NULL DEFAULT 0,
  PRIMARY KEY (company, warehouse, product),
  FOREIGN KEY (company, warehouse) REFERENCES warehouse(company, id),
  FOREIGN KEY (company, product) REFERENCES product(company, id)
);
CREATE INDEX ON stock(company, product);

-- 客户和供应商。balance：客户欠我们多少，或我们欠供应商多少；负数是预收或预付
CREATE TABLE party(
  company      bigint NOT NULL REFERENCES tenant,
  id           bigint NOT NULL DEFAULT nextval('id_seq'),
  kind         text NOT NULL CHECK (kind IN ('customer', 'supplier')),
  name         text NOT NULL,
  contact      text NOT NULL DEFAULT '',
  phone        text NOT NULL DEFAULT '',
  address      text NOT NULL DEFAULT '',
  level        text NOT NULL DEFAULT 'trade' CHECK (level IN ('trade', 'retail')),    -- 默认按批发价还是零售价
  salesman     bigint,
  credit_limit numeric(40,2) CHECK (credit_limit >= 0),                                -- 最多欠多少，空着表示不限
  balance      numeric(40,2) NOT NULL DEFAULT 0,
  is_default   boolean NOT NULL DEFAULT false,
  note         text NOT NULL DEFAULT '',
  pinyin       text NOT NULL DEFAULT '',
  active       boolean NOT NULL DEFAULT true,
  version      int NOT NULL DEFAULT 1,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, id),
  UNIQUE (company, kind, name)
);

-- 资金账户：现金、微信、银行卡
CREATE TABLE fund(
  company    bigint NOT NULL REFERENCES tenant,
  id         bigint NOT NULL DEFAULT nextval('id_seq'),
  name       text NOT NULL,
  balance    numeric(40,2) NOT NULL DEFAULT 0,
  is_default boolean NOT NULL DEFAULT false,
  note       text NOT NULL DEFAULT '',
  active     boolean NOT NULL DEFAULT true,
  PRIMARY KEY (company, id),
  UNIQUE (company, name)
);

-- 所有货单放一张表：销售、进货、退货、订单、出入库、调拨、盘点
CREATE TABLE doc(
  company      bigint NOT NULL REFERENCES tenant,
  id           bigint NOT NULL DEFAULT nextval('id_seq'),
  type         text NOT NULL,
  no           text NOT NULL,
  key          text NOT NULL,                        -- 手机或电脑生成的编号，网络重试时靠它不重复开单
  date         date NOT NULL,
  status       text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'done', 'void')),
  party        bigint,
  warehouse    bigint,
  to_warehouse bigint,
  salesman     bigint,
  goods        numeric(40,2) NOT NULL DEFAULT 0,     -- 各行金额合计
  discount     numeric(40,2) NOT NULL DEFAULT 0,     -- 整单优惠
  fee          numeric(40,2) NOT NULL DEFAULT 0,     -- 其他费用，例如运费
  total        numeric(40,2) NOT NULL DEFAULT 0,     -- 应收或应付 = goods - discount + fee
  paid         numeric(40,2) NOT NULL DEFAULT 0 CHECK (paid >= 0),     -- 开单时当场收付的钱
  paid_fund    bigint,
  settled      numeric(40,2) NOT NULL DEFAULT 0,     -- 已经收付、核销的部分
  cost         numeric(40,2) NOT NULL DEFAULT 0,
  src          bigint,                               -- 从哪张单转来：订单转销售、销售转退货
  closed       boolean NOT NULL DEFAULT false,       -- 订单剩下的不交了
  reason       text NOT NULL DEFAULT '',
  address      text NOT NULL DEFAULT '',
  note         text NOT NULL DEFAULT '',
  maker        bigint NOT NULL,
  approver     bigint,
  created_at   timestamptz NOT NULL DEFAULT now(),
  approved_at  timestamptz,
  version      int NOT NULL DEFAULT 1,
  hash         text NOT NULL DEFAULT '',             -- 最近一次保存的内容摘要：重复提交时分得清是重试，还是改过内容
  printed      int NOT NULL DEFAULT 0,
  PRIMARY KEY (company, id),
  UNIQUE (company, key),
  UNIQUE (company, type, no),
  CHECK (settled >= 0 AND settled <= total),
  FOREIGN KEY (company, party) REFERENCES party(company, id),
  FOREIGN KEY (company, warehouse) REFERENCES warehouse(company, id),
  FOREIGN KEY (company, to_warehouse) REFERENCES warehouse(company, id),
  FOREIGN KEY (company, paid_fund) REFERENCES fund(company, id),
  FOREIGN KEY (company, src) REFERENCES doc(company, id)
);
CREATE INDEX ON doc(company, type, date, id);
CREATE INDEX ON doc(company, party, date);
CREATE INDEX ON doc(company, src) WHERE src IS NOT NULL;
CREATE INDEX ON doc(company, type) WHERE status = 'draft';

CREATE TABLE doc_line(
  company  bigint NOT NULL,
  doc      bigint NOT NULL,
  n        int NOT NULL,
  product  bigint NOT NULL,
  name     text NOT NULL,                            -- 开单当时的名称和规格，商品后来改名不影响旧单
  spec     text NOT NULL DEFAULT '',
  unit     text NOT NULL,
  factor   numeric(40,6) NOT NULL DEFAULT 1,
  qty      numeric(40,6) NOT NULL,                   -- 按所选单位
  base     numeric(40,6) NOT NULL,                   -- 换成基本单位 = qty * factor
  price    numeric(40,4) NOT NULL DEFAULT 0,
  rate     numeric(7,4) NOT NULL DEFAULT 100,        -- 折扣，95 表示九五折
  amount   numeric(40,2) NOT NULL DEFAULT 0,
  net      numeric(40,2) NOT NULL DEFAULT 0,         -- 分摊整单优惠和费用后的金额
  cost     numeric(40,2) NOT NULL DEFAULT 0,
  gift     boolean NOT NULL DEFAULT false,
  book     numeric(40,6),                            -- 盘点时的账面数
  counted_at timestamptz,                            -- 盘点的这一行是什么时候数的
  src_line int,
  done     numeric(40,6) NOT NULL DEFAULT 0,         -- 订单行：已转多少；销售行：已退多少。按基本单位
  note     text NOT NULL DEFAULT '',
  PRIMARY KEY (company, doc, n),
  FOREIGN KEY (company, doc) REFERENCES doc(company, id),
  FOREIGN KEY (company, product) REFERENCES product(company, id)
);
CREATE INDEX ON doc_line(company, product, doc);

-- 库存流水，只加不改。反审核会再记一笔相反的
CREATE TABLE stock_move(
  company   bigint NOT NULL,
  id        bigint NOT NULL DEFAULT nextval('id_seq'),
  at        timestamptz NOT NULL DEFAULT clock_timestamp(),      -- 锁着这个商品时记的，同一个商品的先后顺序就是真实顺序
  date      date NOT NULL,
  kind      text NOT NULL,
  product   bigint NOT NULL,
  warehouse bigint,                                  -- 空着的是成本尾差调整，不涉及实物
  qty       numeric(40,6) NOT NULL,
  cost      numeric(40,2) NOT NULL,
  after     numeric(40,6) NOT NULL,                  -- 这个仓库变动后剩多少
  doc       bigint,
  undo      boolean NOT NULL DEFAULT false,
  PRIMARY KEY (company, id),
  FOREIGN KEY (company, product) REFERENCES product(company, id),
  FOREIGN KEY (company, doc) REFERENCES doc(company, id)
);
CREATE INDEX ON stock_move(company, product, at, id);
CREATE INDEX ON stock_move(company, date);
CREATE INDEX ON stock_move(company, doc);

-- 收支项目：房租、工资、运费
CREATE TABLE cash_item(
  company bigint NOT NULL REFERENCES tenant,
  id      bigint NOT NULL DEFAULT nextval('id_seq'),
  kind    text NOT NULL CHECK (kind IN ('income', 'expense')),
  name    text NOT NULL,
  active  boolean NOT NULL DEFAULT true,
  PRIMARY KEY (company, id),
  UNIQUE (company, kind, name)
);

-- 钱的单：收款、付款、退款、日常收支、账户互转
CREATE TABLE cash(
  company    bigint NOT NULL REFERENCES tenant,
  id         bigint NOT NULL DEFAULT nextval('id_seq'),
  type       text NOT NULL,
  no         text NOT NULL,
  key        text NOT NULL,
  date       date NOT NULL,
  status     text NOT NULL DEFAULT 'done' CHECK (status IN ('done', 'void')),
  party      bigint,
  item       bigint,
  amount     numeric(40,2) NOT NULL CHECK (amount >= 0),             -- 实际收付
  discount   numeric(40,2) NOT NULL DEFAULT 0 CHECK (discount >= 0), -- 抹零、优惠
  used       numeric(40,2) NOT NULL DEFAULT 0 CHECK (used >= 0),     -- 已经核销到单据上的，剩下的是预收或预付
  doc        bigint,                                                 -- 开单时一起收付的，跟着那张单走
  note       text NOT NULL DEFAULT '',
  hash       text NOT NULL DEFAULT '',
  maker      bigint NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, id),
  UNIQUE (company, key),
  UNIQUE (company, type, no),
  CHECK (used <= amount + discount),
  FOREIGN KEY (company, party) REFERENCES party(company, id),
  FOREIGN KEY (company, item) REFERENCES cash_item(company, id),
  FOREIGN KEY (company, doc) REFERENCES doc(company, id)
);
CREATE INDEX ON cash(company, type, date, id);
CREATE INDEX ON cash(company, party, id);
CREATE INDEX ON cash(company, doc) WHERE doc IS NOT NULL;

-- 一张收付款单可以用几个账户
CREATE TABLE cash_fund(
  company bigint NOT NULL,
  cash    bigint NOT NULL,
  fund    bigint NOT NULL,
  amount  numeric(40,2) NOT NULL CHECK (amount <> 0),                -- 进账为正，出账为负
  PRIMARY KEY (company, cash, fund),
  FOREIGN KEY (company, cash) REFERENCES cash(company, id),
  FOREIGN KEY (company, fund) REFERENCES fund(company, id)
);

-- 核销：哪笔钱结清了哪张单
CREATE TABLE alloc(
  company bigint NOT NULL,
  cash    bigint NOT NULL,
  doc     bigint NOT NULL,
  amount  numeric(40,2) NOT NULL CHECK (amount > 0),
  at      timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, cash, doc),
  FOREIGN KEY (company, cash) REFERENCES cash(company, id),
  FOREIGN KEY (company, doc) REFERENCES doc(company, id)
);
CREATE INDEX ON alloc(company, doc);

-- 往来流水和资金流水，只加不改
CREATE TABLE party_move(
  company bigint NOT NULL,
  id      bigint NOT NULL DEFAULT nextval('id_seq'),
  at      timestamptz NOT NULL DEFAULT now(),
  date    date NOT NULL,
  party   bigint NOT NULL,
  kind    text NOT NULL,
  amount  numeric(40,2) NOT NULL,
  after   numeric(40,2) NOT NULL,
  doc     bigint,
  cash    bigint,
  undo    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (company, id),
  FOREIGN KEY (company, party) REFERENCES party(company, id)
);
CREATE INDEX ON party_move(company, party, id);

CREATE TABLE fund_move(
  company bigint NOT NULL,
  id      bigint NOT NULL DEFAULT nextval('id_seq'),
  at      timestamptz NOT NULL DEFAULT now(),
  date    date NOT NULL,
  fund    bigint NOT NULL,
  kind    text NOT NULL,
  amount  numeric(40,2) NOT NULL,
  after   numeric(40,2) NOT NULL,
  cash    bigint,
  note    text NOT NULL DEFAULT '',
  undo    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (company, id),
  FOREIGN KEY (company, fund) REFERENCES fund(company, id)
);
CREATE INDEX ON fund_move(company, fund, id);
CREATE INDEX ON fund_move(company, date);

-- 单号：每家企业、每种单、每天从 1 开始
CREATE TABLE counter(
  company bigint NOT NULL,
  name    text NOT NULL,
  day     date NOT NULL,
  n       int NOT NULL,
  PRIMARY KEY (company, name, day)
);

CREATE TABLE log(
  company bigint NOT NULL,
  id      bigint NOT NULL DEFAULT nextval('id_seq'),
  at      timestamptz NOT NULL DEFAULT now(),
  account bigint NOT NULL,
  name    text NOT NULL,
  action  text NOT NULL,
  target  text NOT NULL DEFAULT '',
  detail  text NOT NULL DEFAULT '',
  secret  boolean NOT NULL DEFAULT false,            -- 说明里有进价类的金额，没有成本权限的人看不到说明
  PRIMARY KEY (company, id)
);

-- 图片本身存在磁盘上，这里只记是谁的、多大
CREATE TABLE file(
  company    bigint NOT NULL REFERENCES tenant,
  id         bigint NOT NULL DEFAULT nextval('id_seq'),
  kind       text NOT NULL,
  size       int NOT NULL,
  maker      bigint NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, id)
);

-- 每个请求先进这里：写明是哪家企业，再取这位员工的权限
CREATE FUNCTION enter(c bigint, a bigint) RETURNS TABLE(
  tenant_name text, seats int, expires date, frozen boolean, settings jsonb, today date,
  name text, phone text, role text, perms text[], see_cost boolean, own_only boolean, warehouses bigint[], active boolean)
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('app.company', c::text, true);
  RETURN QUERY SELECT t.name, t.seats, t.expires, t.frozen, t.settings, current_date,
      m.name, m.phone, m.role, m.perms, m.see_cost, m.own_only, m.warehouses, m.active
    FROM member m JOIN tenant t ON t.id = m.company WHERE m.company = c AND m.account = a;
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['member','warehouse','category','product','product_unit','product_cost','stock','party','fund','doc','doc_line',
                           'stock_move','cash_item','cash','cash_fund','alloc','party_move','fund_move','counter','log','file'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY scope ON %I USING (company = current_setting(''app.company'')::bigint)', t);
    EXECUTE format('GRANT SELECT, INSERT ON %I TO erp_app', t);
  END LOOP;
  -- 流水和日志只能加，不能改也不能删
  FOREACH t IN ARRAY ARRAY['member','warehouse','category','product','product_unit','product_cost','stock','party','fund','doc','doc_line','cash_item','cash','alloc','counter'] LOOP
    EXECUTE format('GRANT UPDATE ON %I TO erp_app', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['category','product_unit','doc_line','alloc'] LOOP
    EXECUTE format('GRANT DELETE ON %I TO erp_app', t);
  END LOOP;
END $$;
ALTER TABLE tenant ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON tenant USING (id = current_setting('app.company')::bigint);
GRANT SELECT, INSERT, UPDATE ON tenant TO erp_app;
GRANT USAGE ON SEQUENCE id_seq TO erp_app;
