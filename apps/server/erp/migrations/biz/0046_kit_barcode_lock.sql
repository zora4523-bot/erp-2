-- 套餐条码不能和商品、单位条码撞号。原来每个条码占一把锁，导入、搬家或恢复一次写上万个条码，会占满整个库共用的锁表：
-- 5000 行、每行三个条码的导入报错，有两万种商品的企业搬不走也恢复不了。
-- 改成每家企业一把：存商品的共用，互不等待；存套餐的独占，等手上的商品存完再核对

-- 先等正在写的存完再换：新旧两版的锁互相看不见，交替那一刻会放进重复的条码。
-- 三张表一下拿不齐就全放开再试：搬家、恢复和注销先删单位再删商品，占着一张等另一张会互相等死，也会一直挡着别人存商品
DO $$
BEGIN
  SET LOCAL lock_timeout = '300ms';
  FOR i IN 1..200 LOOP
    BEGIN
      LOCK TABLE product, product_unit, product_kit IN SHARE MODE;
      RETURN;
    EXCEPTION WHEN lock_not_available THEN
      PERFORM pg_sleep(0.1);
    END;
  END LOOP;
  RAISE EXCEPTION '一分多钟都有人在写商品，这一步没有升级，原来的照常能用。等导入、搬家或恢复做完，再执行一次';
END $$;

CREATE OR REPLACE FUNCTION check_product_kit_barcode() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  book bigint := coalesce((to_jsonb(NEW)->>'edition')::bigint, 0);
  slot int := hashtext('kit_barcode:' || NEW.company::text);
BEGIN
  IF NEW.barcode <> '' THEN
    IF TG_TABLE_NAME = 'product_kit' THEN
      PERFORM pg_advisory_xact_lock(slot, 0);
      IF NOT NEW.removed AND (
        EXISTS (SELECT 1 FROM product p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book)
        OR EXISTS (SELECT 1 FROM product_unit p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book)
      ) THEN
        RAISE EXCEPTION '条码已经用在商品上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_company_barcode_idx';
      END IF;
    ELSE
      PERFORM pg_advisory_xact_lock_shared(slot, 0);
      IF EXISTS (SELECT 1 FROM product_kit WHERE company = NEW.company AND edition = book AND barcode = NEW.barcode AND NOT removed) THEN
        RAISE EXCEPTION '条码已经用在套餐上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_kit_company_barcode_idx';
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;
