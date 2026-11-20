"""Task Pilot 페이지 라우트 및 하단 내비게이션 탭 검증 테스트."""

from __future__ import annotations

from html.parser import HTMLParser
import unittest

import db
from tests.support import IsolatedDbTestCase, app_module


class _TabbarParser(HTMLParser):
    """<nav class="tabbar"> 내부의 탭 링크 속성과 텍스트를 추출하는 파서."""

    def __init__(self) -> None:
        super().__init__()
        self._in_tabbar = False
        self._nav_depth = 0
        self._current_tab: dict[str, object] | None = None
        self._text_parts: list[str] = []
        self.tabs: list[dict[str, object]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        classes = (attr_map.get("class") or "").split()

        if tag == "nav":
            if self._in_tabbar:
                self._nav_depth += 1
            elif "tabbar" in classes:
                self._in_tabbar = True
                self._nav_depth = 1
            return

        if self._in_tabbar and tag == "a" and "tab-link" in classes:
            self._current_tab = {"attrs": attr_map}
            self._text_parts = []

    def handle_data(self, data: str) -> None:
        if self._current_tab is not None:
            self._text_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if self._current_tab is not None and tag == "a":
            label = "".join(self._text_parts).strip()
            self._current_tab["label"] = label
            self.tabs.append(self._current_tab)
            self._current_tab = None
            self._text_parts = []
            return

        if self._in_tabbar and tag == "nav":
            self._nav_depth -= 1
            if self._nav_depth <= 0:
                self._in_tabbar = False


def _extract_tabs(html: str) -> dict[str, dict[str, str | None]]:
    parser = _TabbarParser()
    parser.feed(html)
    return {
        str(item["label"]): dict(item["attrs"])  # type: ignore[arg-type]
        for item in parser.tabs
    }


class PageNavigationTest(IsolatedDbTestCase):
    """HTML 페이지 라우트 응답 및 하단 탭 활성/비활성 상태 검증."""

    def setUp(self) -> None:
        super().setUp()
        app_module.app.config["TESTING"] = True
        self.client = app_module.app.test_client()

    def test_01_tasks_page_renders_and_activates_tab(self) -> None:
        """GET /tasks 응답 200, 제목 표시, 전체 과제 탭 활성, 설정 탭 비활성 검증."""
        res = self.client.get("/tasks")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        self.assertIn("<title>전체 과제 - Task Pilot</title>", html)
        self.assertIn('<h1 class="page-title">전체 과제</h1>', html)
        self.assertIn('id="tasks-controls"', html)
        self.assertIn('id="tasks-list"', html)

        tabs = _extract_tabs(html)
        self.assertEqual(set(tabs.keys()), {"대시보드", "전체 과제", "과제 등록", "설정"})

        tasks_tab = tabs["전체 과제"]
        self.assertEqual(tasks_tab.get("href"), "/tasks")
        self.assertEqual(tasks_tab.get("aria-current"), "page")
        self.assertNotIn("aria-disabled", tasks_tab)

        self.assertNotIn("aria-current", tabs["대시보드"])
        self.assertNotIn("aria-current", tabs["과제 등록"])

        settings_tab = tabs["설정"]
        self.assertEqual(settings_tab.get("href"), "#")
        self.assertEqual(settings_tab.get("aria-disabled"), "true")
        self.assertNotIn("aria-current", settings_tab)

    def test_02_existing_pages_and_detail_route_have_no_regression(self) -> None:
        """대시보드(/), 과제 등록(/tasks/new), 과제 상세(/tasks/<id>) 회귀 없음 검증."""
        # 1) 대시보드 (/)
        dash_res = self.client.get("/")
        self.assertEqual(dash_res.status_code, 200)
        dash_html = dash_res.get_data(as_text=True)
        self.assertIn('<h1 class="page-title">내 과제</h1>', dash_html)
        dash_tabs = _extract_tabs(dash_html)
        self.assertEqual(dash_tabs["대시보드"].get("aria-current"), "page")
        self.assertEqual(dash_tabs["전체 과제"].get("href"), "/tasks")
        self.assertNotIn("aria-disabled", dash_tabs["전체 과제"])
        self.assertNotIn("aria-current", dash_tabs["전체 과제"])
        self.assertEqual(dash_tabs["설정"].get("aria-disabled"), "true")

        # 2) 과제 등록 (/tasks/new)
        new_res = self.client.get("/tasks/new")
        self.assertEqual(new_res.status_code, 200)
        new_html = new_res.get_data(as_text=True)
        self.assertIn('<h1 class="page-title">새 과제 등록</h1>', new_html)
        new_tabs = _extract_tabs(new_html)
        self.assertEqual(new_tabs["과제 등록"].get("aria-current"), "page")
        self.assertEqual(new_tabs["전체 과제"].get("href"), "/tasks")
        self.assertNotIn("aria-disabled", new_tabs["전체 과제"])
        self.assertEqual(new_tabs["설정"].get("aria-disabled"), "true")

        # 3) 과제 상세 (/tasks/<int:task_id>) — <int:task_id> 라우트 충돌 없이 동작
        task_id = db.create_task(title="네비게이션 회귀 확인 과제")
        detail_res = self.client.get(f"/tasks/{task_id}")
        self.assertEqual(detail_res.status_code, 200)
        detail_html = detail_res.get_data(as_text=True)
        self.assertIn('<h1 class="page-title">과제 상세 정보</h1>', detail_html)
        self.assertIn(f'data-task-id="{task_id}"', detail_html)
        detail_tabs = _extract_tabs(detail_html)
        self.assertEqual(detail_tabs["전체 과제"].get("href"), "/tasks")
        self.assertNotIn("aria-disabled", detail_tabs["전체 과제"])
        self.assertEqual(detail_tabs["설정"].get("aria-disabled"), "true")


if __name__ == "__main__":
    unittest.main()
