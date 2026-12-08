"""报告归档领域服务：归档清单的领取复核、补证、受理与完成归档。

- 归档员领取旧报告复核时，存量引用迁移成可分辨新旧的证据记录；
- 迁移与补证冲突时，须找到此前单独保存并能证实同轮发布采用的附件；
- 新报告独立，不能拿它发布时的当前温度补旧报告；
- 完成归档按实际生效的签认办理，网络重试只查原办件。
"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.domain import (
    effective_signed_evidence,
    find_trusted_attachment,
    migrate_report_evidence,
    update_module_entry,
)
from app.services.report_generate import ReportGenerateService
from app.store import store


class ReportArchiveService(BaseModuleService):
    MODULE = "report_archive"
    ENTITY = "归档办件"
    OPERATION_TERM = "领取复核"
    ACTION_HOLD = None
    LIST_FIELDS = ["归档号", "报告编号", "对应桥梁", "归档员", "补证负责人",
                   "封存回执", "回执状态", "签认结果", "备注说明"]
    REQUIRED_FIELDS = ["报告编号"]
    STATUS_ORDER = ["待领取", "复核中", "已受理", "已归档"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values):
        report_no = str(values.get("报告编号") or "").strip()
        report = store.find_by_field("report_generate", "报告编号", report_no)
        if report is None:
            return None, ["报告编号(报告不存在)"]
        if report.get("status") not in ("已发布", "已归档"):
            return None, ["报告编号(报告未发布)"]
        # 同一报告只办一件：重复登记返回原办件
        existing = next((r for r in store.rows(self.MODULE)
                         if r.get("报告编号") == report_no), None)
        if existing is not None:
            return existing, []
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        entry["归档号"] = entry.get("归档号") or f"ARCH-2026-{entry['id']:03d}"
        entry["对应桥梁"] = entry.get("对应桥梁") or report.get("对应桥梁", "")
        entry["归档员"] = entry.get("归档员") or ""
        entry["补证负责人"] = entry.get("补证负责人") or ""
        entry["封存回执"] = entry.get("封存回执") or f"SEAL-2026-{entry['id']:03d}"
        entry["回执状态"] = entry.get("回执状态") or "未生效"
        entry["签认结果"] = entry.get("签认结果") or ""
        return entry, missing

    def run_action(self, entry_id, action, operator=None, params=None):
        handlers = {
            "领取复核": self._claim,
            "提交补证": self._supplement,
            "受理归档": self._accept,
            "完成归档": self._complete,
        }
        handler = handlers.get(action)
        if handler is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        return handler(entry_id, operator, params or {})

    def _claim(self, entry_id, operator, params):
        """归档员领取复核：旧报告的存量引用随之迁移成旧-迁移证据记录。"""
        with store.edit(self.MODULE):
            case = store.find(self.MODULE, entry_id)
            if case is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            if case.get("status") != "待领取":
                return dict(case), (f"归档办件{case['归档号']}此前已由"
                                    f"{case.get('归档员') or '归档员'}领取复核")
            case["status"] = "复核中"
            case["归档员"] = operator or case.get("归档员") or ""
            case["pending"] = True
            snapshot = dict(case)
        report = store.find_by_field("report_generate", "报告编号", snapshot["报告编号"])
        if report is not None:
            migrate_report_evidence(report)
        return snapshot, f"归档办件{snapshot['归档号']}已领取复核，存量引用已迁移"

    def _supplement(self, entry_id, operator, params):
        """审核人员补证：缺证证据补齐原值，新报告的当前值不能拿来补旧报告。"""
        source_no = str(params.get("来源编号") or "").strip()
        if not source_no:
            return None, "提交补证需提供来源编号"
        value_from = str(params.get("取值来源编号") or source_no).strip()
        temperature = str(params.get("温度值") or "").strip()
        probability = str(params.get("预测概率") or "").strip()
        if not (temperature or probability):
            return None, "提交补证需提供温度值或预测概率"
        with store.edit(self.MODULE):
            case = store.find(self.MODULE, entry_id)
            if case is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            if case.get("status") not in ("复核中", "已受理"):
                return None, f"归档办件{case['归档号']}未领取复核，不能补证"
            report_no = case["报告编号"]
            evidence = next(
                (e for e in store.rows("report_evidence")
                 if e.get("报告编号") == report_no
                 and e.get("来源编号") == source_no
                 and e.get("取值状态") == "缺证"), None)
            if evidence is None:
                return None, f"报告{report_no}没有来源{source_no}的缺证证据待补"
            # 新报告独立：不能拿它发布时的当前温度补旧报告
            other = next(
                (e for e in store.rows("report_evidence")
                 if e.get("来源编号") == value_from
                 and e.get("报告编号") != report_no
                 and e.get("新旧标记") == "新-发布"), None)
            if other is not None:
                return None, (f"来源{value_from}是{other['报告编号']}发布时的证据，"
                              f"新报告独立，不能拿它的当前温度补旧报告")
            updates = {}
            trusted = None
            if evidence.get("证据类别") == "预测证据":
                # 迁移与补证冲突时，须找到单独保存且同轮可信的附件佐证
                trusted = find_trusted_attachment(source_no)
                if trusted is None:
                    return None, (f"来源{source_no}缺少单独保存的同轮可信附件，"
                                  f"无法证实同轮发布采用，不能补证")
                if probability:
                    updates["预测概率"] = probability
                if temperature:
                    updates["温度值"] = temperature
            else:
                if temperature:
                    updates["温度值"] = temperature
                if probability:
                    updates["预测概率"] = probability
            if not updates:
                return None, "提交补证需提供与证据类别相符的原值"
            updates["取值状态"] = "有原值"
            note = f"{operator or '审核人'}补证"
            if trusted:
                note += f"，单独保存附件{trusted['附件编号']}佐证同轮发布"
            updates["备注说明"] = "；".join(
                part for part in [evidence.get("备注说明", ""), note] if part)
            evidence_id = evidence["id"]
            case["补证负责人"] = operator or case.get("补证负责人") or ""
            snapshot = dict(case)
        update_module_entry("report_evidence", evidence_id, updates)
        if trusted is not None:
            store.add_cross_ref("report_evidence", evidence_id,
                                "evidence_attachment", trusted["id"],
                                "evidence_supported_by_attachment")
        return snapshot, f"来源{source_no}补证完成，取值状态已更新为有原值"

    def _accept(self, entry_id, operator, params):
        """受理归档：封存回执生效，旧归档受理后原回执是否生效可查。"""
        with store.edit(self.MODULE):
            case = store.find(self.MODULE, entry_id)
            if case is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            if case.get("status") == "已归档":
                return dict(case), f"归档办件{case['归档号']}已归档"
            if case.get("status") == "已受理":
                return dict(case), (f"归档办件{case['归档号']}已受理，"
                                    f"封存回执{case['封存回执']}{case['回执状态']}")
            case["status"] = "已受理"
            case["回执状态"] = "生效"
            if not case.get("封存回执"):
                case["封存回执"] = f"SEAL-2026-{case['id']:03d}"
            snapshot = dict(case)
        return snapshot, (f"归档办件{snapshot['归档号']}已受理，"
                          f"封存回执{snapshot['封存回执']}已生效")

    def _complete(self, entry_id, operator, params):
        """完成归档：按实际生效的签认办理，不要求审核员重新确认。

        归档列表没接到更新回执时，以实际生效的确认为准补齐签认结果；
        未确认资料不当作生效；网络中断后重试只查原办件。
        """
        with store.edit(self.MODULE):
            case = store.find(self.MODULE, entry_id)
            if case is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            if case.get("status") == "已归档":
                return dict(case), (f"归档办件{case['归档号']}已归档，"
                                    f"网络重试请查原办件{case['归档号']}")
            report_no = case["报告编号"]
            effective = effective_signed_evidence(report_no)
            if not effective:
                return None, (f"归档办件{case['归档号']}无已生效的签认证据，"
                              f"无法完成归档")
            if not case.get("签认结果"):
                case["签认结果"] = "；".join(
                    f"证据{e['证据编号']}({e['来源编号']})签认生效" for e in effective)
            case["status"] = "已归档"
            case["pending"] = False
            case["回执状态"] = "生效"
            snapshot = dict(case)
        for ev in store.rows("report_evidence"):
            if ev.get("报告编号") == report_no and ev.get("status") != "已封存":
                update_module_entry("report_evidence", ev["id"],
                                    {"status": "已封存", "pending": False})
        report = store.find_by_field("report_generate", "报告编号", report_no)
        if report is not None and report.get("status") != "已归档":
            ReportGenerateService().run_action(report["id"], "归档报告")
        return snapshot, (f"归档办件{snapshot['归档号']}已完成归档，"
                          f"封存回执{snapshot['封存回执']}生效")
