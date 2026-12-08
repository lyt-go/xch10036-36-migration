"""报告归档业务测试：证据迁移、补证签认、附件确认与归档幂等。

运行方式：
    cd backend
    .venv/bin/python -m pytest tests/test_report_archive.py

与 test_cross_module.py 共用同一临时库时，本文件在其后执行。
"""

from __future__ import annotations

import os
import sys
import tempfile

# 使用临时文件数据库替代 :memory:，确保所有连接看到同一数据
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if "WORKBENCH_DB" not in os.environ:
    tmpdir = tempfile.mkdtemp(prefix="test_db_")
    os.environ["WORKBENCH_DB"] = os.path.join(tmpdir, "workbench.sqlite3")

from app.store import store
from app.services.damage_predict import DamagePredictService
from app.services.evidence_attachment import EvidenceAttachmentService
from app.services.report_archive import ReportArchiveService
from app.services.report_generate import ReportGenerateService
from app.services.domain import receipt_pending_materials, update_module_entry


def evidence_of(report_no):
    return [e for e in store.rows("report_evidence") if e.get("报告编号") == report_no]


class TestReportArchiveWorkflow:
    """按业务顺序执行：发布留存 → 领取迁移 → 补证 → 确认 → 签认 → 受理 → 完成归档。"""

    def test_01_publish_snapshots_new_evidence(self):
        """新报告发布：只留关联编号，同时把来源原值留存为新-发布证据并登记办件。"""
        service = ReportGenerateService()
        entry, msg = service.run_action(entry_id=2, action="审核发布")
        assert entry is not None and entry["status"] == "已发布", f"审核发布失败: {msg}"

        evidence = evidence_of("REPO-002")
        assert len(evidence) == 2, f"应留存预测与温度两条证据, got {len(evidence)}"
        assert all(e["新旧标记"] == "新-发布" for e in evidence)
        assert all(e["取值状态"] == "有原值" for e in evidence)
        prob = next(e for e in evidence if e["证据类别"] == "预测证据")
        temp = next(e for e in evidence if e["证据类别"] == "温度证据")
        assert prob["预测概率"] == "35.2%" and prob["来源编号"] == "DAMA-002"
        assert temp["温度值"] == "48.2°C" and temp["来源编号"] == "TEMP-002"

        # 发布后自动登记归档办件（待领取）
        case = store.find_by_field("report_archive", "报告编号", "REPO-002")
        assert case is not None and case["status"] == "待领取"
        assert case["封存回执"] and case["回执状态"] == "未生效"

    def test_02_claim_migrates_old_refs(self):
        """归档员领取旧报告复核：存量引用迁移成旧-迁移证据，缺原值显示缺证。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=1, action="领取复核", operator="王岚")
        assert entry is not None, f"领取复核失败: {msg}"
        assert entry["status"] == "复核中" and entry["归档员"] == "王岚"

        evidence = evidence_of("REPO-001")
        assert len(evidence) >= 2, f"存量引用应迁移出证据记录, got {len(evidence)}"
        assert all(e["新旧标记"] == "旧-迁移" for e in evidence)
        # 温度和预测概率没有已保存数值时显示缺证
        assert all(e["取值状态"] == "缺证" for e in evidence)
        assert all(not e["温度值"] and not e["预测概率"] for e in evidence)
        # 旧单当时的来源号与结论继续可查
        assert {"DAMA-001", "TEMP-001"} <= {e["来源编号"] for e in evidence}
        assert all("78.5%" in e["当时结论"] for e in evidence)

    def test_03_claim_retry_is_idempotent(self):
        """重复领取与迁移只查原办件，不重复生成证据。"""
        before = len(evidence_of("REPO-001"))
        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=1, action="领取复核", operator="王岚")
        assert entry is not None and "已" in msg
        assert len(evidence_of("REPO-001")) == before

    def test_04_supplement_finds_trusted_attachment(self):
        """迁移与补证冲突：实际找到单独保存且同轮可信的附件佐证后补齐原值。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(
            entry_id=1, action="提交补证", operator="张丰龙",
            params={"来源编号": "DAMA-001", "预测概率": "78.5%"})
        assert entry is not None, f"补证失败: {msg}"
        assert entry["补证负责人"] == "张丰龙"

        ev = next(e for e in evidence_of("REPO-001") if e["来源编号"] == "DAMA-001")
        assert ev["取值状态"] == "有原值" and ev["预测概率"] == "78.5%"
        assert "ATT-001" in ev["备注说明"]
        refs = store.get_cross_refs("report_evidence", ev["id"])
        assert any(r["ref_type"] == "evidence_supported_by_attachment"
                   and r["module"] == "evidence_attachment"
                   for r in refs["outgoing"])

    def test_05_supplement_rejects_new_report_temperature(self):
        """新报告独立：不能拿它发布时的当前温度补旧报告。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(
            entry_id=1, action="提交补证", operator="张丰龙",
            params={"来源编号": "TEMP-001", "温度值": "48.2°C", "取值来源编号": "TEMP-002"})
        assert entry is None, "拿新报告的当前温度补旧报告应被拒绝"
        assert "新报告独立" in msg

    def test_06_supplement_temperature_with_own_source(self):
        """旧报告自己的来源可以补证温度原值。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(
            entry_id=1, action="提交补证", operator="张丰龙",
            params={"来源编号": "TEMP-001", "温度值": "32.5°C"})
        assert entry is not None, f"补证失败: {msg}"
        ev = next(e for e in evidence_of("REPO-001") if e["来源编号"] == "TEMP-001")
        assert ev["取值状态"] == "有原值" and ev["温度值"] == "32.5°C"

    def test_07_confirm_attachment_from_predict(self):
        """从损伤预测审核入口确认附件确属这次预测和模型轮次。"""
        service = DamagePredictService()
        entry, msg = service.run_action(entry_id=1, action="确认附件", operator="张丰龙")
        assert entry is not None, f"确认附件失败: {msg}"

        att = store.find_by_field("evidence_attachment", "附件编号", "ATT-001")
        assert att["分析员确认"] == "是" and att["status"] == "已确认"
        # 同轮不可信的新附件不在确认范围
        att2 = store.find_by_field("evidence_attachment", "附件编号", "ATT-002")
        assert att2["分析员确认"] == "否"
        # 在损伤预测查到哪一次人工确认生效
        prediction = store.find("damage_predict", 1)
        assert "ATT-001" in prediction["确认记录"]
        assert "张丰龙" in prediction["确认记录"]
        # 从原报告能看到本次确证的对应关系
        ev = next(e for e in evidence_of("REPO-001") if e["来源编号"] == "DAMA-001")
        assert ev["工程证据"] == "是" and ev["确认人"] == "张丰龙"
        assert ev["status"] == "已确认"

    def test_08_unsigned_old_material_cannot_sign(self):
        """未正式签认的旧材料不能冒充证据：未经分析员确认不能签认。"""
        service = EvidenceAttachmentService()
        entry, msg = service.run_action(entry_id=3, action="签认附件", operator="张丰龙")
        assert entry is None and "确认" in msg
        att = store.find("evidence_attachment", 3)
        assert att["签认状态"] == "未签认"

    def test_09_sign_attachment_lands_on_archive_case(self):
        """审核人员完成补证后，签认结果落到归档清单供实际归档人使用。"""
        service = EvidenceAttachmentService()
        entry, msg = service.run_action(entry_id=1, action="签认附件", operator="张丰龙")
        assert entry is not None, f"签认附件失败: {msg}"
        assert entry["签认状态"] == "已签认"

        case = store.find_by_field("report_archive", "报告编号", "REPO-001")
        assert "ATT-001" in case["签认结果"]
        ev = next(e for e in evidence_of("REPO-001") if e["来源编号"] == "DAMA-001")
        assert ev["status"] == "已签认"

    def test_10_accept_archive_receipt_effective(self):
        """旧归档受理后，原封存回执是否已生效可查。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=1, action="受理归档")
        assert entry is not None, f"受理归档失败: {msg}"
        assert entry["status"] == "已受理" and entry["回执状态"] == "生效"

        # 种子里的旧归档已受理，原封存回执已生效
        case3 = store.find_by_field("report_archive", "封存回执", "SEAL-2026-003")
        assert case3["status"] == "已受理" and case3["回执状态"] == "生效"

    def test_11_complete_archive_resolves_receipt_conflict(self):
        """签认已生效但归档列表没接到更新回执：用原归档号完成归档，不重新确认。"""
        case = store.find_by_field("report_archive", "报告编号", "REPO-001")
        # 模拟归档列表没接到更新回执
        update_module_entry("report_archive", case["id"], {"签认结果": ""})

        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=case["id"], action="完成归档")
        assert entry is not None, f"完成归档失败: {msg}"
        assert entry["status"] == "已归档"
        assert entry["归档号"] == "ARCH-2026-001"
        assert entry["签认结果"], "应按实际生效的确认补齐签认结果"

        report = store.find_by_field("report_generate", "报告编号", "REPO-001")
        assert report["status"] == "已归档"
        assert all(e["status"] == "已封存" for e in evidence_of("REPO-001"))
        # 另一份未确认资料不被当作生效
        att2 = store.find_by_field("evidence_attachment", "附件编号", "ATT-002")
        assert att2["分析员确认"] == "否" and att2["签认状态"] == "未签认"

    def test_12_complete_archive_retry_finds_original(self):
        """网络中断后重试归档只会查到原办件。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=1, action="完成归档")
        assert entry is not None and "原办件" in msg
        cases = [c for c in store.rows("report_archive") if c.get("报告编号") == "REPO-001"]
        assert len(cases) == 1

    def test_13_receipt_resumes_unfinished_materials(self):
        """从原归档回执可以接续未办完的材料。"""
        pending = receipt_pending_materials("SEAL-2026-003")
        assert pending is not None and pending["回执是否生效"] is True
        assert any(e["取值状态"] == "缺证" for e in pending["unfinished_evidence"])
        assert any(a["附件编号"] == "ATT-003" for a in pending["unsigned_attachments"])

        done = receipt_pending_materials("SEAL-2026-001")
        assert done is not None and done["unfinished_evidence"] == []

    def test_14_new_report_stays_independent(self):
        """新报告使用自己发布时的证据，旧报告归档不影响新报告。"""
        evidence = evidence_of("REPO-004")
        assert evidence and all(e["新旧标记"] == "新-发布" for e in evidence)
        assert all(e["取值状态"] == "有原值" for e in evidence)
        case = store.find_by_field("report_archive", "报告编号", "REPO-004")
        assert case["status"] == "待领取"
        report = store.find_by_field("report_generate", "报告编号", "REPO-004")
        assert report["status"] == "已发布"

    def test_15_migrated_evidence_shows_missing(self):
        """旧报告缺原值的引用：温度与预测概率没有已保存数值时显示缺证。"""
        ev_prob = store.find_by_field("report_evidence", "证据编号", "EVID-0501")
        assert ev_prob["取值状态"] == "缺证" and not ev_prob["预测概率"]
        ev_temp = store.find_by_field("report_evidence", "证据编号", "EVID-0502")
        assert ev_temp["取值状态"] == "缺证" and not ev_temp["温度值"]
        # 旧单当时的来源号与结论继续可查
        assert ev_prob["来源编号"] == "DAMA-003"
        assert "62.1%" in ev_prob["当时结论"]

    def test_16_unsigned_attachment_needs_owner(self):
        """未签认的新附件要有负责补证的人。"""
        service = EvidenceAttachmentService()
        entry, missing = service.create_entry({
            "附件编号": "ATT-100", "预测编号": "DAMA-001", "模型轮次": "LSTM-时序预测v2",
        })
        assert entry is None and "补证负责人" in missing

        entry, missing = service.create_entry({
            "附件编号": "ATT-100", "预测编号": "DAMA-001",
            "模型轮次": "LSTM-时序预测v2", "补证负责人": "李岚",
        })
        assert entry is not None and entry["签认状态"] == "未签认"
        assert entry["补证负责人"] == "李岚"

    def test_17_complete_archive_without_effective_evidence_fails(self):
        """没有已生效的签认证据时不能完成归档。"""
        service = ReportArchiveService()
        entry, msg = service.run_action(entry_id=3, action="完成归档")
        assert entry is None and "签认证据" in msg

    def test_18_confirm_attachment_requires_trusted(self):
        """没有同轮可信附件的预测不能确认附件。"""
        service = DamagePredictService()
        entry, msg = service.run_action(entry_id=3, action="确认附件", operator="张丰龙")
        assert entry is None and "同轮可信" in msg
