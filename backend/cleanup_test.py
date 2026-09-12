# -*- coding: utf-8 -*-
"""清理测试数据 A001-A003 并删除 A004 待重新采集。"""
import sys

sys.path.insert(0, '.')
from app.db import SessionLocal
from app.models import (ImportJob, ImportJobItem, Product, ProductImage,
                        ProductSku, SourceSnapshot, Supplier)

db = SessionLocal()
for code in ('A001', 'A002', 'A003', 'A004'):
    p = db.query(Product).filter(Product.product_code == code).first()
    if not p:
        print(code, 'not found')
        continue
    db.query(ProductImage).filter(ProductImage.product_id == p.id).delete()
    db.query(ProductSku).filter(ProductSku.product_id == p.id).delete()
    db.query(SourceSnapshot).filter(SourceSnapshot.product_id == p.id).delete()
    items = db.query(ImportJobItem).filter(ImportJobItem.product_id == p.id).all()
    for it in items:
        it.product_id = None
    db.delete(p)
    print(code, 'deleted')
# 清理所有旧导入任务记录
db.query(ImportJobItem).delete()
db.query(ImportJob).delete()
print('import jobs cleared')
# 孤儿供应商清理
for s in db.query(Supplier).all():
    if not s.products:
        db.delete(s)
db.commit()
db.close()
print('done')
