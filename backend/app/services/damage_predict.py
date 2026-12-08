"""损伤预测领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from datetime import date

from app.services.base import BaseModuleService
from app.services.domain import confirm_attachments_for_prediction, on_damage_predicted
from app.store import store


class DamagePredictService(BaseModuleService):
    MODULE = "damage_predict"
    ENTITY = "预测结果"
    OPERATION_TERM = "审核预测"
    ACTION_HOLD = None
    LIST_FIELDS = ["预测编号", "对应桥梁", "预测模型", "损伤类型", "发生概率", "预测周期", "分析人", "分析时间"]
    REQUIRED_FIELDS = ["预测编号", "对应桥梁", "预测模型"]
    STATUS_ORDER = ["已生成", "已审核", "预警发布", "已解除"]
    ACTION_RULES = {"审核预测": "已审核", "发布预警": "预警发布", "解除预警": "已解除"}
    NEGATIVE_ACTIONS = []

    def _post_action(self, entry, action):
        if action == "审核预测":
            on_damage_predicted(entry)

    def run_action(self, entry_id, action, operator=None, params=None):
        if action == "确认附件":
            return self._confirm_attachment(entry_id, operator)
        return super().run_action(entry_id, action, operator=operator, params=params)

    def _confirm_attachment(self, entry_id, operator):
        """审核入口：分析员确认同轮可信附件确属这次预测和模型轮次。

        没有分析员确认的附件在评估报告归档中只能查来源，不能作为工程证据。
        """
        with store.edit(self.MODULE):
            prediction = store.find(self.MODULE, entry_id)
            if prediction is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            snapshot = dict(prediction)
        confirmed, already = confirm_attachments_for_prediction(snapshot, operator)
        if confirmed is None:
            if already:
                return snapshot, f"预测{snapshot['预测编号']}的同轮可信附件此前已确认"
            return None, f"预测{snapshot['预测编号']}没有同轮可信附件可确认"
        confirmer = operator or snapshot.get("分析人", "")
        note = "、".join(att["附件编号"] for att in confirmed)
        record = (f"{date.today().isoformat()} {confirmer}确认附件{note}"
                  f"确属本轮次{snapshot.get('预测模型', '')}")
        # 在损伤预测上留下哪一次人工确认生效的记录
        with store.edit(self.MODULE):
            row = store.find(self.MODULE, entry_id)
            history = str(row.get("确认记录") or "")
            row["确认记录"] = "；".join(part for part in [history, record] if part)
        return snapshot, f"附件{note}已经分析员确认，确属本次预测和模型轮次"
