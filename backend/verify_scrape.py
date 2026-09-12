# -*- coding: utf-8 -*-
"""核对重新采集后的详情图 / SKU 图 / 数据完整性。"""
import io
import sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
sys.path.insert(0, '.')
from app.db import SessionLocal
from app.models import Product, ProductImage

db = SessionLocal()
p = db.query(Product).filter(Product.product_code == 'A001').first()
print('title:', p.work_title)
imgs = db.query(ProductImage).filter(ProductImage.product_id == p.id).all()
print('images total:', len(imgs))
by_type = {}
for i in imgs:
    by_type.setdefault(i.image_type, []).append(i)
for t, lst in by_type.items():
    print(' ', t, len(t and lst))
print('skus:')
for s in p.skus:
    print('  ', s.internal_sku_code, s.work_specification_json,
          s.source_unit_price_cents, 'stock:', s.source_stock,
          'img:', (s.source_sku_image_url or 'None')[:70])
db.close()
