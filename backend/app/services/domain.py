"""跨模块领域逻辑：实现10组跨模块贯通数据链路。

链路清单：
1. 传感器部署(确认部署) → 自动关联到桥梁档案
2. 应变数据(数据校验) → 关联到对应的传感器
3. 振动数据(频谱分析) → 关联到对应的传感器
4. 位移监测(核对数据) → 关联到对应的传感器
5. 损伤预测(审核预测) → 关联到对应桥梁的病害记录
6. 荷载试验(确认正常/标记异常) → 触发维修方案创建
7. 巡检任务(完成任务) → 关联到桥梁档案
8. 病害记录(确认病害) → 关联桥梁档案状态
9. 腐蚀监测(标记维修) → 触发病害记录创建
10. 报告生成(审核发布) → 关联损伤预测与监测数据

报告归档链路：
- 报告发布时只留预测和监测的关联编号，另把来源原值留存为新-发布证据
- 旧报告的存量引用迁移成旧-迁移证据，温度与预测概率缺原值时显示缺证
- 迁移与补证冲突时，查找此前单独保存且同轮可信的附件佐证
- 分析员从损伤预测审核入口确认附件确属本次预测和模型轮次
- 审核人签认后签认结果落到归档清单，供实际归档人完成原归档
"""

from __future__ import annotations

from datetime import date
from typing import Any

from app.store import store


def on_sensor_confirmed(entry: dict[str, Any]):
    """传感器部署确认后，自动关联到桥梁档案。

    跨模块链路 #1：传感器部署 → 桥梁档案
    如果传感器备注中包含桥梁名称，则建立跨模块引用。
    """
    remark = entry.get("备注说明", "")
    pos = entry.get("安装位置", "")
    # 尝试从安装位置或备注中提取桥梁关联
    bridge_name = None
    for b_row in store.rows("bridge_register"):
        bname = b_row.get("桥梁名称", "")
        if bname and (bname in remark or bname in pos):
            bridge_name = bname
            break
    if not bridge_name:
        # 默认关联到第一条已建档的桥梁
        for b_row in store.rows("bridge_register"):
            if b_row.get("status") == "已建档":
                bridge_name = b_row["桥梁名称"]
                break
    if bridge_name:
        store.add_cross_ref("sensor_deploy", entry["id"], "bridge_register",
                            _find_bridge_id(bridge_name), "sensor_to_bridge")


def _find_bridge_id(bridge_name: str) -> int:
    for row in store.rows("bridge_register"):
        if row.get("桥梁名称") == bridge_name:
            return row["id"]
    return -1


def _find_sensor_id(sensor_no: str) -> int:
    for row in store.rows("sensor_deploy"):
        if row.get("传感器编号") == sensor_no:
            return row["id"]
    return -1


def _find_defect_id(defect_no: str) -> int:
    for row in store.rows("defect_record"):
        if row.get("病害编号") == defect_no:
            return row["id"]
    return -1


def on_strain_checked(entry: dict[str, Any]):
    """应变数据校验后，关联到对应的传感器。

    跨模块链路 #2：应变数据 → 传感器部署
    通过传感器编号建立关联。
    """
    sensor_no = entry.get("传感器编号", "")
    sid = _find_sensor_id(sensor_no)
    if sid > 0:
        store.add_cross_ref("strain_data", entry["id"], "sensor_deploy", sid, "data_to_sensor")


def on_vibration_analyzed(entry: dict[str, Any]):
    """振动数据频谱分析后，关联到对应的传感器。

    跨模块链路 #3：振动数据 → 传感器部署
    """
    sensor_no = entry.get("传感器编号", "")
    sid = _find_sensor_id(sensor_no)
    if sid > 0:
        store.add_cross_ref("vibration_data", entry["id"], "sensor_deploy", sid, "data_to_sensor")


def on_displacement_reviewed(entry: dict[str, Any]):
    """位移监测核对后，关联到对应的传感器。

    跨模块链路 #4：位移监测 → 传感器部署
    """
    sensor_no = entry.get("传感器编号", "")
    sid = _find_sensor_id(sensor_no)
    if sid > 0:
        store.add_cross_ref("displacement_data", entry["id"], "sensor_deploy", sid, "data_to_sensor")


def on_damage_predicted(entry: dict[str, Any]):
    """损坏预测审核后，关联到对应桥梁的病害记录。

    跨模块链路 #5：损伤预测 → 病害记录
    根据对应桥梁找到该桥下的病害记录并建立关联。
    """
    bridge_name = entry.get("对应桥梁", "")
    defect_rows = [
        row for row in store.rows("defect_record")
        if row.get("对应桥梁") == bridge_name
    ]
    for d_row in defect_rows:
        store.add_cross_ref("damage_predict", entry["id"], "defect_record", d_row["id"],
                            "predict_to_defect")


def on_load_test_result(entry: dict[str, Any], abnormal: bool = False):
    """荷载试验出结果后，关联到对应桥梁的已有维修方案。

    跨模块链路 #6：荷载试验 → 维修方案
    找到同一桥梁下的维修方案并建立关联。
    """
    if not abnormal:
        return
    bridge_name = entry.get("对应桥梁", "")
    # 找对应桥梁下已有的维修方案
    for rp_row in store.rows("repair_plan"):
        defect_ref = rp_row.get("对应病害", "")
        for d_row in store.rows("defect_record"):
            if d_row.get("病害编号") == defect_ref and d_row.get("对应桥梁") == bridge_name:
                store.add_cross_ref("load_test", entry["id"], "repair_plan", rp_row["id"],
                                    "test_to_repair")
                return
    # 如果没有已有维修方案，就关联到接口的病害记录
    for d_row in store.rows("defect_record"):
        if d_row.get("对应桥梁") == bridge_name:
            store.add_cross_ref("load_test", entry["id"], "defect_record", d_row["id"],
                                "test_to_defect")
            return


def on_inspection_done(entry: dict[str, Any]):
    """巡检任务完成后，关联到桥梁档案。

    跨模块链路 #7：巡检任务 → 桥梁档案
    """
    bridge_name = entry.get("对应桥梁", "")
    bid = _find_bridge_id(bridge_name)
    if bid > 0:
        store.add_cross_ref("inspection_task", entry["id"], "bridge_register", bid,
                            "inspection_to_bridge")


def on_defect_confirmed(entry: dict[str, Any]):
    """病害记录确认后，关联桥梁档案状态。

    跨模块链路 #8：病害记录 → 桥梁档案
    """
    bridge_name = entry.get("对应桥梁", "")
    bid = _find_bridge_id(bridge_name)
    if bid > 0:
        store.add_cross_ref("defect_record", entry["id"], "bridge_register", bid,
                            "defect_to_bridge")


def on_corrosion_needs_repair(entry: dict[str, Any]):
    """腐蚀监测标记维修后，关联到对应桥梁的已有病害记录。

    跨模块链路 #9：腐蚀监测 → 病害记录
    找到同一桥梁下已存在的病害记录并建立关联。
    """
    bridge_name = entry.get("对应桥梁", "")
    for d_row in store.rows("defect_record"):
        if d_row.get("对应桥梁") == bridge_name:
            store.add_cross_ref("corrosion_monitor", entry["id"], "defect_record", d_row["id"],
                                "corrosion_to_defect")
            return


def on_report_published(entry: dict[str, Any]):
    """报告发布后，关联损伤预测与监测数据。

    跨模块链路 #10：报告生成 → 损伤预测 + 传感器数据
    发布时只留下预测和监测的关联编号，来源原值由证据记录留存。
    """
    bridge_name = entry.get("对应桥梁", "")
    # 关联损伤预测
    for p_row in store.rows("damage_predict"):
        if p_row.get("对应桥梁") == bridge_name:
            store.add_cross_ref("report_generate", entry["id"], "damage_predict", p_row["id"],
                                "report_to_predict")
    # 关联所有监测数据
    monitor_modules = ["strain_data", "vibration_data", "displacement_data",
                       "temperature_monitor", "wind_monitor"]
    for m_name in monitor_modules:
        for m_row in store.rows(m_name):
            if (m_row.get("对应桥梁") == bridge_name or
                m_row.get("桥梁名称") == bridge_name):
                store.add_cross_ref("report_generate", entry["id"], m_name, m_row["id"],
                                    "report_to_monitor")


# ===== 报告归档与证据记录 =====

# 需要留存原值的来源模块：证据类别、来源取值字段、证据留存字段
EVIDENCE_SOURCES = {
    "damage_predict": ("预测证据", "发生概率", "预测概率"),
    "temperature_monitor": ("温度证据", "箱梁温度", "温度值"),
}


def _source_no(module: str, row: dict[str, Any] | None) -> str:
    if not row:
        return ""
    return str(row.get("预测编号") or row.get("记录编号") or "")


def evidence_value_state(category: str, temperature: str, probability: str) -> str:
    """温度和预测概率没有已保存数值时，显示缺证。"""
    temp = str(temperature or "").strip()
    prob = str(probability or "").strip()
    if category == "预测证据":
        return "有原值" if prob else "缺证"
    if category == "温度证据":
        return "有原值" if temp else "缺证"
    return "有原值" if (temp or prob) else "缺证"


def update_module_entry(module: str, entry_id: int, updates: dict[str, Any]):
    """在本模块独立事务里更新记录字段（跨模块写操作的统一出口）。"""
    with store.edit(module):
        row = store.find(module, entry_id)
        if row is None:
            return None
        row.update(updates)
        return row


def _new_evidence(rows: list[dict[str, Any]], next_id: int, report: dict[str, Any],
                  module: str, source_no: str, temperature: str, probability: str,
                  mark: str, note: str) -> dict[str, Any]:
    category = EVIDENCE_SOURCES[module][0]
    return {
        "id": next_id,
        "status": "待确认", "pending": True, "abnormal": False,
        "证据编号": f"EVID-{next_id:04d}",
        "报告编号": report["报告编号"],
        "来源模块": module,
        "来源编号": source_no,
        "证据类别": category,
        "温度值": temperature,
        "预测概率": probability,
        "取值状态": evidence_value_state(category, temperature, probability),
        "新旧标记": mark,
        "工程证据": "否",
        "确认人": "",
        "当时结论": report.get("主要结论", ""),
        "备注说明": note,
    }


def snapshot_publish_evidence(report: dict[str, Any]) -> list[dict[str, Any]]:
    """新报告发布时把预测/温度来源的当前值留存为新-发布证据，并登记归档办件。

    已留存过证据的报告重复发布时只查原记录，不重复留存。
    """
    bridge = report.get("对应桥梁", "")
    created: list[dict[str, Any]] = []
    with store.edit("report_evidence"):
        rows = store.rows("report_evidence")
        if any(r.get("报告编号") == report["报告编号"] for r in rows):
            return []
        next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        for module, (_, value_field, target_field) in EVIDENCE_SOURCES.items():
            for src in store.rows(module):
                if src.get("对应桥梁") != bridge:
                    continue
                value = str(src.get(value_field, "") or "").strip()
                evidence = _new_evidence(
                    rows, next_id, report, module, _source_no(module, src),
                    value if target_field == "温度值" else "",
                    value if target_field == "预测概率" else "",
                    "新-发布", "发布时留存来源原值",
                )
                rows.append(evidence)
                created.append(dict(evidence))
                next_id += 1
    for ev in created:
        store.add_cross_ref("report_generate", report["id"],
                            "report_evidence", ev["id"], "report_has_evidence")
    ensure_archive_case(report)
    return created


def find_trusted_attachment(predict_no: str) -> dict[str, Any] | None:
    """此前单独保存且能证实同轮发布采用的附件。"""
    for att in store.rows("evidence_attachment"):
        if (att.get("预测编号") == predict_no
                and att.get("保存方式") == "单独保存"
                and att.get("同轮可信") == "是"):
            return att
    return None


def migrate_report_evidence(report: dict[str, Any]) -> list[dict[str, Any]]:
    """把已发布旧报告的存量引用迁移成旧-迁移证据记录。

    旧报告缺原值的引用迁移后温度与预测概率显示缺证，来源号与当时结论继续可查；
    迁移与补证冲突时，实际找到此前单独保存并能证实同轮发布采用的附件佐证。
    已迁移过的报告只返回现有记录，保证重试幂等。
    """
    linked: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    with store.edit("report_evidence"):
        rows = store.rows("report_evidence")
        existing = [r for r in rows if r.get("报告编号") == report["报告编号"]]
        if existing:
            return existing
        created: list[dict[str, Any]] = []
        refs = store.get_cross_refs("report_generate", report["id"])["outgoing"]
        next_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        for ref in refs:
            module = ref["module"]
            if module not in EVIDENCE_SOURCES:
                continue
            source = store.find(module, ref["id"])
            source_no = _source_no(module, source)
            trusted = (find_trusted_attachment(source_no)
                       if EVIDENCE_SOURCES[module][0] == "预测证据" else None)
            note = "存量引用迁移，原值缺证"
            if trusted:
                note = f"存量引用迁移，原值缺证；单独保存附件{trusted['附件编号']}佐证同轮发布"
            evidence = _new_evidence(
                rows, next_id, report, module, source_no, "", "",
                "旧-迁移", note,
            )
            rows.append(evidence)
            created.append(dict(evidence))
            linked.append((dict(evidence), trusted))
            next_id += 1
    for ev, trusted in linked:
        store.add_cross_ref("report_generate", report["id"],
                            "report_evidence", ev["id"], "report_has_evidence")
        if trusted:
            store.add_cross_ref("report_evidence", ev["id"],
                                "evidence_attachment", trusted["id"],
                                "evidence_supported_by_attachment")
    return created


def ensure_archive_case(report: dict[str, Any]) -> dict[str, Any]:
    """为已发布报告登记归档办件；已存在时返回原办件（网络重试只查原办件）。"""
    existing = store.find_by_field("report_archive", "报告编号", report["报告编号"])
    if existing:
        return existing
    with store.edit("report_archive"):
        rows = store.rows("report_archive")
        existing = next((r for r in rows if r.get("报告编号") == report["报告编号"]), None)
        if existing:
            return existing
        new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        case = {
            "id": new_id,
            "status": "待领取", "pending": True, "abnormal": False,
            "归档号": f"ARCH-2026-{new_id:03d}",
            "报告编号": report["报告编号"],
            "对应桥梁": report.get("对应桥梁", ""),
            "归档员": "",
            "补证负责人": "",
            "封存回执": f"SEAL-2026-{new_id:03d}",
            "回执状态": "未生效",
            "签认结果": "",
            "备注说明": "报告发布后自动登记的归档办件",
        }
        rows.append(case)
        return dict(case)


def confirm_attachments_for_prediction(prediction: dict[str, Any], operator: str | None):
    """分析员确认同轮可信附件确属这次预测和模型轮次。

    返回 (本次确认的附件列表, 此前已确认的附件列表)；没有可确认附件时返回 (None, already)。
    """
    confirmer = operator or prediction.get("分析人", "")
    today = date.today().isoformat()
    with store.edit("evidence_attachment"):
        rows = store.rows("evidence_attachment")
        pending = [
            a for a in rows
            if a.get("预测编号") == prediction.get("预测编号")
            and a.get("模型轮次") == prediction.get("预测模型")
            and a.get("同轮可信") == "是"
            and a.get("分析员确认") != "是"
        ]
        already = [
            a for a in rows
            if a.get("预测编号") == prediction.get("预测编号")
            and a.get("分析员确认") == "是"
        ]
        if not pending:
            return None, already
        confirmed = []
        for att in pending:
            att["分析员确认"] = "是"
            att["status"] = "已确认"
            att["pending"] = False
            att["确认人"] = confirmer
            att["确认时间"] = today
            confirmed.append(dict(att))
    for att in confirmed:
        store.add_cross_ref("damage_predict", prediction["id"],
                            "evidence_attachment", att["id"], "predict_confirms_attachment")
        # 确认的附件落到报告证据上，从原报告能看到本次确证的对应关系
        for ev in store.rows("report_evidence"):
            if ev.get("来源编号") == att["预测编号"]:
                update_module_entry("report_evidence", ev["id"], {
                    "工程证据": "是",
                    "确认人": confirmer,
                    "status": "已确认" if ev.get("status") == "待确认" else ev.get("status"),
                })
                store.add_cross_ref("damage_predict", prediction["id"],
                                    "report_evidence", ev["id"], "predict_confirms_evidence")
    return confirmed, already


def propagate_sign_off(attachment: dict[str, Any], operator: str) -> str:
    """审核人正式签认证据来自这次轮次，签认结果落到归档清单供实际归档人使用。"""
    today = date.today().isoformat()
    result_text = (f"附件{attachment['附件编号']}经{operator}签认，"
                   f"确属轮次{attachment.get('模型轮次', '')}")
    report_nos: list[str] = []
    for ev in store.rows("report_evidence"):
        if ev.get("来源编号") == attachment.get("预测编号") and ev.get("工程证据") == "是":
            update_module_entry("report_evidence", ev["id"], {
                "status": "已签认",
                "签认人": operator,
                "签认时间": today,
            })
            report_nos.append(ev["报告编号"])
    for report_no in dict.fromkeys(report_nos):
        case = store.find_by_field("report_archive", "报告编号", report_no)
        if case:
            update_module_entry("report_archive", case["id"], {"签认结果": result_text})
    return result_text


def effective_signed_evidence(report_no: str) -> list[dict[str, Any]]:
    """报告实际生效的签认证据：经分析员确认且已签认，未确认资料不算生效。"""
    return [
        e for e in store.rows("report_evidence")
        if e.get("报告编号") == report_no
        and e.get("工程证据") == "是"
        and e.get("status") in ("已签认", "已封存")
    ]


def receipt_pending_materials(receipt_no: str) -> dict[str, Any] | None:
    """按封存回执查归档办件：回执是否生效，以及可接续的未办完材料。"""
    case = store.find_by_field("report_archive", "封存回执", receipt_no)
    if case is None:
        return None
    evidence = [e for e in store.rows("report_evidence")
                if e.get("报告编号") == case.get("报告编号")]
    predict_nos = {e.get("来源编号") for e in evidence if e.get("证据类别") == "预测证据"}
    attachments = [a for a in store.rows("evidence_attachment")
                   if a.get("预测编号") in predict_nos]
    return {
        "case": case,
        "回执是否生效": case.get("回执状态") == "生效",
        "unfinished_evidence": [e for e in evidence if e.get("status") != "已封存"],
        "unsigned_attachments": [a for a in attachments if a.get("签认状态") != "已签认"],
    }