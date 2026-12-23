"""TestPilot Streamlit workbench. It only talks to the FastAPI backend over REST."""
from __future__ import annotations

import os
import time
from typing import Any

import httpx
import streamlit as st

st.set_page_config(page_title="TestPilot · 智能测试工作台", page_icon="🧪", layout="wide")

DEFAULT_API = os.getenv("TESTPILOT_API_URL", "http://127.0.0.1:8000")
DEFAULT_TARGET = os.getenv("TESTPILOT_MOCK_URL", "http://127.0.0.1:8001")

STATUS_LABEL = {
    "created": "已创建",
    "running": "运行中",
    "waiting_review": "等待审核",
    "completed": "已完成",
    "failed": "失败",
}
STATUS_COLOR = {
    "created": "#64748b",
    "running": "#2563eb",
    "waiting_review": "#d97706",
    "completed": "#16a34a",
    "failed": "#dc2626",
}
NODE_LABEL = {
    "load_context": "加载上下文",
    "requirement_agent": "Requirement Agent · 需求分析",
    "test_design_agent": "Test Design Agent · 用例设计 (RAG)",
    "post_validate": "后置校验",
    "human_review": "人工审核",
    "execute_tests": "确定性执行器 · pytest + HTTPX",
    "defect_analysis_agent": "Defect Analysis Agent · 缺陷归因",
    "report_generator": "Report Generator · 报告生成",
    "runner": "工作流调度",
    "api": "API",
}


def api_request(method: str, path: str, **kwargs: Any) -> Any:
    base = st.session_state.get("api_base", DEFAULT_API).rstrip("/")
    try:
        response = httpx.request(method, f"{base}{path}", timeout=kwargs.pop("timeout", 60.0), **kwargs)
    except httpx.HTTPError as exc:
        st.error(f"无法连接后端 {base}：{exc}")
        st.stop()
    if response.status_code >= 400:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise RuntimeError(f"{response.status_code} {detail}")
    if "application/json" in response.headers.get("content-type", ""):
        return response.json()
    return response.text


def refresh_while_running(task: dict[str, Any]) -> None:
    if task.get("status") == "running" and st.session_state.get("auto_refresh", True):
        time.sleep(1.5)
        st.rerun()


def render_header() -> None:
    st.markdown(
        """
        <div style="padding:18px 22px;border-radius:14px;background:linear-gradient(135deg,#312e81,#4f46e5);color:#fff;margin-bottom:14px">
          <div style="font-size:13px;letter-spacing:.08em;opacity:.85">MULTI-AGENT API TESTING</div>
          <div style="font-size:28px;font-weight:700;margin-top:2px">🧪 TestPilot 智能测试工作台</div>
          <div style="font-size:13px;opacity:.9;margin-top:4px">需求分析 → 用例设计（RAG）→ 人工审核 → 确定性执行 → 缺陷归因 → 测试报告</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_sidebar() -> str:
    with st.sidebar:
        st.markdown("### ⚙️ 连接配置")
        st.session_state["api_base"] = st.text_input("后端地址", value=st.session_state.get("api_base", DEFAULT_API))
        try:
            health = api_request("GET", "/health", timeout=5)
            mode = health.get("llm_mode")
            st.caption(f"后端在线 · 模型模式：`{mode}` · Key 已配置：{health.get('llm_configured')}")
        except Exception as exc:  # noqa: BLE001
            st.warning(f"后端未就绪：{exc}")
        st.session_state["auto_refresh"] = st.checkbox("运行中自动刷新", value=st.session_state.get("auto_refresh", True))
        st.divider()
        page = st.radio("导航", ["任务列表", "新建任务"], key="nav")
        if st.session_state.get("selected_task_id"):
            st.caption(f"当前任务：{st.session_state['selected_task_id'][:8]}")
        st.divider()
        st.caption("V0.1.0 MVP · 后端 FastAPI + LangGraph")
    return page


def render_create() -> None:
    st.subheader("新建测试任务")
    st.caption("输入需求文档，TestPilot 将自动完成需求分析、用例设计、执行与缺陷分析。")
    with st.form("create_task_form"):
        title = st.text_input("任务标题", value="订单服务 V1.0 测试")
        uploaded = st.file_uploader("上传需求文档（.md / .txt / .pdf）", type=["md", "markdown", "txt", "pdf"])
        requirement_text = st.text_area(
            "或直接粘贴需求文本",
            height=220,
            placeholder="例如：用户登录后只能查询自己的订单；已发货订单不能取消……",
            value="",
        )
        col1, col2 = st.columns([2, 1])
        with col1:
            target_url = st.text_input("目标环境 Base URL", value=DEFAULT_TARGET)
        with col2:
            auto_approve = st.checkbox("跳过人工审核", value=False, help="演示/评估时可自动批准全部用例")
        submitted = st.form_submit_button("创建并运行", type="primary", width="stretch")

    if not submitted:
        return
    try:
        payload: dict[str, Any] = {
            "title": title.strip() or "测试任务",
            "target_base_url": target_url.strip() or None,
            "auto_approve": auto_approve,
        }
        if uploaded is not None:
            files = {"file": (uploaded.name, uploaded.getvalue(), uploaded.type or "application/octet-stream")}
            uploaded_meta = api_request("POST", "/api/documents", files=files)
            payload["document_id"] = uploaded_meta["document_id"]
            st.info(f"文档已解析：{uploaded_meta['filename']}（{uploaded_meta['chars']} 字）")
        elif requirement_text.strip():
            payload["requirement_text"] = requirement_text.strip()
        else:
            st.warning("请上传需求文档或粘贴需求文本")
            return
        with st.spinner("创建任务并启动工作流…"):
            task = api_request("POST", "/api/tasks", json=payload)
            api_request("POST", f"/api/tasks/{task['id']}/run")
        st.session_state["selected_task_id"] = task["id"]
        st.rerun()
    except Exception as exc:  # noqa: BLE001
        st.error(f"创建失败：{exc}")


def render_task_list() -> None:
    st.subheader("任务列表")
    col1, col2 = st.columns([5, 1])
    with col2:
        if st.button("刷新", width="stretch"):
            st.rerun()
    try:
        data = api_request("GET", "/api/tasks?limit=50")
    except Exception as exc:  # noqa: BLE001
        st.error(f"加载失败：{exc}")
        return
    items = data.get("items", [])
    if not items:
        st.info("还没有测试任务。前往「新建任务」开始第一次测试。")
        return
    st.caption(f"共 {data.get('total', len(items))} 个任务")
    rows = [
        {
            "标题": item["title"],
            "状态": STATUS_LABEL.get(item["status"], item["status"]),
            "当前节点": NODE_LABEL.get(item.get("current_node") or "", item.get("current_node") or "-"),
            "创建时间": (item.get("created_at") or "")[:19].replace("T", " "),
            "task_id": item["id"],
        }
        for item in items
    ]
    st.dataframe(rows, width="stretch", hide_index=True)
    options = {f"{item['title']} · {item['id'][:8]} · {STATUS_LABEL.get(item['status'], item['status'])}": item["id"] for item in items}
    choice = st.selectbox("打开任务", options=list(options.keys()))
    if st.button("查看详情", type="primary"):
        st.session_state["selected_task_id"] = options[choice]
        st.rerun()


def _render_timeline(events: list[dict[str, Any]]) -> None:
    if not events:
        return
    lines = []
    for event in events:
        if event["event_type"] not in {"node_start", "node_end", "error", "status"}:
            continue
        icon = {"node_start": "▶️", "node_end": "✅", "error": "❌", "status": "🏁"}.get(event["event_type"], "•")
        node = NODE_LABEL.get(event["node"], event["node"])
        duration = f" · {event['duration_ms']:.0f} ms" if event.get("duration_ms") is not None else ""
        payload = event.get("payload") or {}
        extra = ""
        if event["event_type"] == "node_end" and payload.get("summary"):
            extra = f" · {payload['summary']}"
        if event["event_type"] == "error" and payload.get("error"):
            extra = f" · {payload['error'][:120]}"
        if event["event_type"] == "status" and payload.get("status"):
            extra = f" · {payload['status']}"
        lines.append(f"- {icon} **{node}**{duration}{extra}")
    st.markdown("\n".join(lines))


def render_detail(task_id: str) -> None:
    try:
        task = api_request("GET", f"/api/tasks/{task_id}")
    except Exception as exc:  # noqa: BLE001
        st.error(f"任务不存在或加载失败：{exc}")
        if st.button("返回任务列表"):
            st.session_state.pop("selected_task_id", None)
            st.rerun()
        return

    top_l, top_r = st.columns([6, 1])
    with top_l:
        status = task["status"]
        color = STATUS_COLOR.get(status, "#64748b")
        st.markdown(
            f"<div style='font-size:22px;font-weight:700'>{task['title']}</div>"
            f"<div style='margin-top:4px'><span style='background:{color};color:#fff;padding:2px 10px;border-radius:999px;font-size:12px'>{STATUS_LABEL.get(status, status)}</span>"
            f"<span style='color:#64748b;font-size:12px;margin-left:8px'>任务 {task_id} · 目标 {task['target_base_url']}</span></div>",
            unsafe_allow_html=True,
        )
    with top_r:
        if st.button("← 返回列表", width="stretch"):
            st.session_state.pop("selected_task_id", None)
            st.rerun()

    if task.get("error"):
        st.error(f"任务失败原因：{task['error']}")

    stats = task.get("stats") or {}
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("生成用例", stats.get("cases_total", 0))
    c2.metric("批准用例", stats.get("cases_approved", 0))
    c3.metric("已执行", stats.get("executed", 0))
    c4.metric("通过", stats.get("passed", 0))
    c5.metric("失败 / 错误", f"{stats.get('failed', 0)} / {stats.get('error', 0)}")
    pass_rate = stats.get("pass_rate")
    c6.metric("通过率", f"{round(pass_rate * 100, 1)}%" if pass_rate is not None else "-")

    with st.expander("Agent 执行过程（Trace）", expanded=True):
        _render_timeline(task.get("recent_events") or [])
        st.caption(f"Token 消耗：输入 {task.get('token_in', 0)} / 输出 {task.get('token_out', 0)}")

    refresh_while_running(task)

    if task["status"] == "waiting_review":
        st.divider()
        st.subheader("🧑‍⚖️ 人工审核：选择要执行的测试用例")
        try:
            cases = api_request("GET", f"/api/tasks/{task_id}/cases").get("cases", [])
        except Exception as exc:  # noqa: BLE001
            st.error(f"加载用例失败：{exc}")
            return
        selected: list[str] = []
        for case in cases:
            request = case.get("request") or {}
            expected = case.get("expected") or {}
            checked = st.checkbox(
                f"**{case['case_key']} · {case['title']}**　`{case['category']}`　`{case['priority']}`",
                value=True,
                key=f"approve_{task_id}_{case['case_key']}",
            )
            if checked:
                selected.append(case["case_key"])
            with st.container(border=True):
                st.code(f"{request.get('method')} {request.get('path')}  →  HTTP {expected.get('status_code')}", language="http")
                details = []
                if request.get("json") is not None:
                    details.append(f"Body: {request['json']}")
                if expected.get("json_assertions"):
                    details.append(f"断言: {expected['json_assertions']}")
                if case.get("rationale"):
                    details.append(f"设计理由: {case['rationale']}")
                if case.get("knowledge_refs"):
                    details.append(f"知识引用: {', '.join(case['knowledge_refs'])}")
                if details:
                    st.caption(" ｜ ".join(details))
        col_a, col_b = st.columns([1, 3])
        with col_a:
            if st.button("✅ 批准并执行", type="primary", width="stretch"):
                if not selected:
                    st.warning("至少保留一条用例（全部驳回会导致任务失败）。")
                else:
                    try:
                        with st.spinner("提交审批并恢复工作流…"):
                            api_request("POST", f"/api/tasks/{task_id}/approve", json={"approved_case_ids": selected})
                        st.rerun()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"审批失败：{exc}")
        with col_b:
            st.caption(f"已选择 {len(selected)} / {len(cases)} 条；被取消勾选的用例不会执行，状态会标记为 rejected。")
        return

    if stats.get("executed", 0) > 0 or task["status"] in {"completed", "failed"}:
        st.divider()
        try:
            results = api_request("GET", f"/api/tasks/{task_id}/results")
        except Exception as exc:  # noqa: BLE001
            st.error(f"加载结果失败：{exc}")
            return
        tab1, tab2, tab3 = st.tabs(["📊 执行结果", "🐞 缺陷分析", "📄 测试报告"])
        with tab1:
            executions = results.get("executions", [])
            if not executions:
                st.info("暂无用例执行记录。")
            else:
                rows = [
                    {
                        "用例": e["case_key"],
                        "结果": {"passed": "✅ 通过", "failed": "❌ 失败", "error": "⚠️ 错误"}.get(e["status"], e["status"]),
                        "HTTP": e.get("http_status"),
                        "耗时(ms)": round(e.get("duration_ms") or 0, 1),
                        "说明": e.get("assertion_message") or "",
                    }
                    for e in executions
                ]
                st.dataframe(rows, width="stretch", hide_index=True)
                for e in executions:
                    if e["status"] != "passed":
                        with st.expander(f"{e['case_key']} 详情 · {e['status']}"):
                            if e.get("assertion_message"):
                                st.write(e["assertion_message"])
                            st.code(e.get("response_excerpt") or "(empty response)", language="json")
        with tab2:
            defects = results.get("defects", [])
            if not defects:
                st.success("本次执行没有失败用例，未产生缺陷。")
            for d in defects:
                emoji = {"critical": "🔴", "high": "🟠", "medium": "🔵", "low": "⚪"}.get(d["severity"], "⚪")
                st.markdown(f"{emoji} **[{d['severity'].upper()}] {d['title']}** · `{d['case_key']}` · `{d['category']}`")
                evidence = d.get("evidence") or {}
                with st.container(border=True):
                    st.write(f"**预期**：{evidence.get('expected', '')}")
                    st.write(f"**实际**：{evidence.get('actual', '')}")
                    st.write(f"**规则依据**：{evidence.get('rule_ref') or '无'}")
                    st.write(f"**根因分析**：{d.get('root_cause') or '无'}")
                    st.write(f"**修复建议**：{d.get('suggestion') or '无'}")
                    st.caption(f"置信度 {d.get('confidence', 0):.2f}")
        with tab3:
            if not task.get("report_path"):
                st.info("报告尚未生成。")
            else:
                try:
                    report = api_request("GET", f"/api/tasks/{task_id}/report?format=json")
                    st.download_button("下载 Markdown 报告", data=report["markdown"], file_name=f"testpilot_report_{task_id[:8]}.md", mime="text/markdown")
                    if report.get("html"):
                        st.download_button("下载 HTML 报告", data=report["html"], file_name=f"testpilot_report_{task_id[:8]}.html", mime="text/html")
                    st.markdown("---")
                    st.markdown(report["markdown"])
                except Exception as exc:  # noqa: BLE001
                    st.error(f"加载报告失败：{exc}")
        return

    if task["status"] == "running":
        st.info("工作流运行中，页面将自动刷新；可点击「刷新」手动更新。")
        if st.button("🔄 刷新进度"):
            st.rerun()


def main() -> None:
    st.session_state.setdefault("api_base", DEFAULT_API)
    render_header()
    page = render_sidebar()
    if st.session_state.get("selected_task_id"):
        render_detail(st.session_state["selected_task_id"])
    elif page == "任务列表":
        render_task_list()
    else:
        render_create()


main()