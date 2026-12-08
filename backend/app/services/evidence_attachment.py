"""证据附件领域服务：单独保存的同轮可信附件经分析员确认、审核人签认后方可作证据。"""
from __future__ import annotations

from datetime import date

from app.services.base import BaseModuleService
from app.services.domain import propagate_sign_off
from app.store import store


class EvidenceAttachmentService(BaseModuleService):
    MODULE = "evidence_attachment"
    ENTITY = "证据附件"
    OPERATION_TERM = "签认附件"
    ACTION_HOLD = None
    LIST_FIELDS = ["附件编号", "预测编号", "模型轮次", "保存方式", "同轮可信",
                   "分析员确认", "补证负责人", "签认状态", "备注说明"]
    REQUIRED_FIELDS = ["附件编号", "预测编号", "模型轮次"]
    STATUS_ORDER = ["待核对", "已确认", "已签认", "已作废"]
    ACTION_RULES = {"作废附件": "已作废"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values):
        # 未签认的新附件要有负责补证的人
        signed = str(values.get("签认状态") or "未签认").strip() == "已签认"
        if not signed and not str(values.get("补证负责人") or "").strip():
            return None, ["补证负责人"]
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        if not entry.get("保存方式"):
            entry["保存方式"] = "单独保存"
        if not entry.get("同轮可信"):
            entry["同轮可信"] = "否"
        if not entry.get("分析员确认"):
            entry["分析员确认"] = "否"
        if not entry.get("签认状态"):
            entry["签认状态"] = "未签认"
        return entry, missing

    def run_action(self, entry_id, action, operator=None, params=None):
        if action == "签认附件":
            return self._sign(entry_id, operator)
        return super().run_action(entry_id, action, operator=operator, params=params)

    def _sign(self, entry_id, operator):
        """审核人正式签认证据来自这次轮次；未经分析员确认的附件不能签认。"""
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("签认状态") == "已签认":
                return dict(entry), f"附件{entry['附件编号']}此前已签认"
            if entry.get("分析员确认") != "是":
                return None, f"附件{entry['附件编号']}未经分析员确认，不能签认"
            signer = operator or "审核人"
            entry["签认状态"] = "已签认"
            entry["status"] = "已签认"
            entry["pending"] = False
            entry["签认人"] = signer
            entry["签认时间"] = date.today().isoformat()
            snapshot = dict(entry)
        propagate_sign_off(snapshot, signer)
        return snapshot, f"附件{snapshot['附件编号']}已签认，签认结果已落到归档清单"
