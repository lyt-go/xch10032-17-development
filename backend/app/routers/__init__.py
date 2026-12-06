"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

证据卷工作流路由必须先于通用资源路由注册：其 ``/api/evidence/...`` 与
``/api/groundwater/...`` 多段路径虽然不会被 ``/api/{module}`` 命中，但
带 int 约束的 ``/api/{module}/{entry_id}`` 可能抢先校验，故把专用路由
放在最前。
"""
from app.routers import cross_module, evidence, resource

ROUTERS = [evidence, cross_module, resource]
