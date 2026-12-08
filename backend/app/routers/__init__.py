"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import archive, resource, cross_ref

# 归档查询路由含 /api/archive 固定前缀，须先于 /api/{module} 动态路由注册。
ROUTERS = [archive, resource, cross_ref]
