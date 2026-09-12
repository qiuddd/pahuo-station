"""库存编辑 / 一键同步库存回归测试（用临时内存库，绝不碰真实 data/app.db）。"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Product, ProductSku
from app.services import product_service as ps


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def product(db):
    p = Product(product_code="T001", source_platform="1688",
                source_product_id="1", manual_sale_status="unlisted")
    db.add(p)
    db.flush()
    for i in (1, 2):
        db.add(ProductSku(product_id=p.id, internal_sku_code=f"T001-{i:03d}",
                          source_sku_id=f"s{i}", source_stock=10,
                          stock_status="low_stock"))
    db.commit()
    db.refresh(p)
    return p


def test_update_sku_stock_persists(db, product):
    """SKU 库存可单独编辑（历史 bug：字段未纳入 PATCH，静默不生效）。"""
    sku = product.skus[0]
    ps.update_sku(db, sku, {"source_stock": 500})
    db.refresh(sku)
    assert sku.source_stock == 500
    # 库存状态随阈值联动（默认阈值 50 → 500 为有货）
    assert sku.stock_status == "in_stock"
    # 另一个 SKU 不受影响
    assert product.skus[1].source_stock == 10


def test_update_sku_stock_zero_is_out_of_stock(db, product):
    sku = product.skus[0]
    ps.update_sku(db, sku, {"source_stock": 0})
    db.refresh(sku)
    assert sku.source_stock == 0
    assert sku.stock_status == "out_of_stock"


def test_update_sku_stock_none_is_unknown(db, product):
    sku = product.skus[0]
    ps.update_sku(db, sku, {"source_stock": None})
    db.refresh(sku)
    assert sku.source_stock is None
    assert sku.stock_status == "unknown"


def test_bulk_update_stock_syncs_all(db, product):
    """一键同步库存：商品全部 SKU 统一设为同一值。"""
    ps.bulk_update_stock(db, product, 888)
    db.refresh(product)
    assert [s.source_stock for s in product.skus] == [888, 888]
    assert all(s.stock_status == "in_stock" for s in product.skus)


def test_bulk_update_stock_to_unknown(db, product):
    ps.bulk_update_stock(db, product, None)
    db.refresh(product)
    assert all(s.source_stock is None for s in product.skus)
    assert all(s.stock_status == "unknown" for s in product.skus)
