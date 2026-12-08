"""报告生成领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.domain import on_report_published, snapshot_publish_evidence
from app.store import store


class ReportGenerateService(BaseModuleService):
    MODULE = "report_generate"
    ENTITY = "评估报告"
    OPERATION_TERM = "提交审核"
    ACTION_HOLD = None
    LIST_FIELDS = ["报告编号", "对应桥梁", "报告类型", "评估等级", "主要结论", "编制人", "编制日期", "备注说明"]
    REQUIRED_FIELDS = ["报告编号", "对应桥梁", "报告类型"]
    STATUS_ORDER = ["编制中", "待审核", "已发布", "已归档"]
    ACTION_RULES = {"提交审核": "待审核", "审核发布": "已发布", "归档报告": "已归档"}
    NEGATIVE_ACTIONS = []

    def _post_action(self, entry, action):
        if action == "审核发布":
            on_report_published(entry)

    def run_action(self, entry_id, action, operator=None, params=None):
        # 只有真正从待审核转为已发布时才留存新-发布证据；
        # 已发布的旧报告重复发布只留关联编号，不覆盖存量证据。
        entry = store.find(self.MODULE, entry_id)
        prev_status = entry.get("status") if entry else None
        result, message = super().run_action(entry_id, action, operator=operator, params=params)
        if result is not None and action == "审核发布" and prev_status != "已发布":
            snapshot_publish_evidence(result)
        return result, message
