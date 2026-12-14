"""Run a real PDF review to verify the citation fix; no mocked API responses."""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pdf', type=Path, required=True)
    parser.add_argument('--url', default='http://127.0.0.1:3011')
    parser.add_argument('--output', type=Path, default=Path('reports/citation-fix'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    status = {'request_id': None, 'task': None, 'parsed_chars': 0}
    errors = []
    http_failures = []
    started = time.monotonic()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        page.on('pageerror', lambda err: errors.append(str(err)))

        def on_response(response):
            if '/proxy/' not in response.url:
                return
            if response.status >= 400:
                http_failures.append({'url': response.url, 'status': response.status})
            if response.request.method == 'POST' and response.url.endswith('/api/v1/audit'):
                status['request_id'] = response.json().get('request_id')
                print('request_id', status['request_id'], flush=True)
            elif '/api/v1/task/' in response.url and response.status == 200:
                status['task'] = response.json()
            elif response.url.endswith('/convert/from-path') and response.status == 200:
                data = response.json()
                status['parsed_chars'] = len(data.get('markdown') or data.get('markdown_content') or '')

        page.on('response', on_response)
        page.goto(args.url, wait_until='networkidle', timeout=60000)
        expect(page.get_by_text('所有服务运行正常', exact=True)).to_be_visible(timeout=30000)
        page.get_by_label('选择论文 PDF', exact=True).set_input_files(str(args.pdf.resolve()))
        expect(page.get_by_role('button', name='开始论文评阅', exact=True)).to_be_enabled(timeout=600000)
        page.screenshot(path=str(args.output / 'live-pdf-ready.png'), full_page=True)
        print('pdf_parse_ready', status['parsed_chars'], 'elapsed_s', round(time.monotonic() - started, 1), flush=True)
        page.get_by_role('button', name='开始论文评阅', exact=True).click()
        last_progress = None
        deadline = time.monotonic() + 1800
        while time.monotonic() < deadline:
            task = status['task'] or {}
            progress = task.get('progress')
            if progress != last_progress:
                print('progress', json.dumps(progress, ensure_ascii=False), 'elapsed_s', round(time.monotonic() - started, 1), flush=True)
                last_progress = progress
            if page.locator('.reflection-report-section').count():
                break
            if task.get('overall_status') == 'FAILED':
                raise AssertionError('Real orchestrator task failed: ' + str(task.get('message', '')))
            page.wait_for_timeout(2000)
        else:
            raise TimeoutError('Real paper review did not complete within 30 minutes')

        task = status['task'] or {}
        report = task.get('aggregated_report') or {}
        groups = report.get('details_by_agent') or {}
        safe_groups = {name: {'status': value.get('status'), 'score': value.get('score')} for name, value in groups.items()}
        assert len(groups) == 4 and all(value.get('status') == 'SUCCESS' for value in groups.values()), safe_groups
        body = page.locator('body').inner_text()
        for text in ['建议进一步核对原文', '置信度0.03低于阈值0.7', '引用风格与配置不一致，建议使用数字编号引用', '正文存在引用标注，但未检测到参考文献列表', '文献审计组的结论仅针对引用格式']:
            assert text not in body, 'Unexpected UI finding: ' + text
        reflection = report.get('reflection') or {}
        filter_audit = (reflection.get('plugin_metadata') or {}).get('paper_issue_filter') or {}
        assert filter_audit.get('status') == 'filtered', filter_audit
        feedback = page.locator('.reflection-report-section').inner_text()
        internal_phrases = [
            '审计组的发现正确', '审计组指出', '审计组未检查', '两者不矛盾',
            '格式检查的发现正确', '格式检查指出', '引用检查未检查',
        ]
        for phrase in internal_phrases:
            assert phrase not in feedback, 'Internal commentary in feedback: ' + phrase
        for key in ('critical_issues', 'major_issues', 'minor_issues'):
            for issue in reflection.get(key) or []:
                visible_issue = str(issue.get('description') or '') + ' ' + str(issue.get('evidence') or '')
                assert '审计组' not in visible_issue, visible_issue
        mentor_paragraphs = page.locator('.mentor-prose p').all_text_contents()
        assert 3 <= len(mentor_paragraphs) <= 8, mentor_paragraphs
        mentor_text = '\n\n'.join(mentor_paragraphs)
        assert args.pdf.stem not in mentor_text
        assert not re.search(r'\[(?:[A-Za-z_ -]+|[\u4e00-\u9fff]{2,20})\]', mentor_text), mentor_text
        assert not any(mark in mentor_text for mark in ['。；', '。。', '；。', '论文原文显示，#'])
        assert all(len(paragraph) <= 600 for paragraph in mentor_paragraphs)
        (args.output / 'mentor-review.md').write_text(mentor_text, encoding='utf-8')
        paper_id = reflection.get('paper_id') or report.get('paper_id')
        report_response = page.request.get(
            args.url + '/proxy/reflection/api/report/' + str(paper_id), timeout=30000,
        )
        assert report_response.ok, report_response.status
        downloaded_report = report_response.text().replace('\r\n', '\n').replace('\r', '\n')
        assert re.findall(r'^## ([^\n]+)$', downloaded_report, re.MULTILINE) == [
            '一、基本信息', '二、导师评语', '三、论文问题清单',
        ], 'Downloaded report must contain only the three author-facing sections'
        assert '### 3.3 冲突裁决详情' not in downloaded_report
        assert mentor_text in downloaded_report, 'Mentor paragraph formatting must survive the report download'
        for phrase in internal_phrases:
            assert phrase not in downloaded_report, 'Internal commentary in downloaded report: ' + phrase
        (args.output / 'downloaded-review-report.md').write_text(downloaded_report, encoding='utf-8')
        assert page.locator('.score-value').count() == 0  # ensure the redesigned UI is under test
        expect(page.locator('.score-ring')).to_be_visible()
        page.evaluate("document.activeElement?.blur(); window.scrollTo({top:0,behavior:'instant'})")
        page.locator('.ant-message-notice').last.wait_for(state='hidden', timeout=8000)
        page.screenshot(path=str(args.output / 'live-review-complete.png'), full_page=True)
        page.locator('.reflection-report-section').scroll_into_view_if_needed()
        page.screenshot(path=str(args.output / 'live-paper-feedback.png'))
        summary = {
            'verified_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'mode': 'real PDF upload, real MinerU, real four-agent audit and reflection; no mocks',
            'input_pdf': args.pdf.name, 'request_id': status['request_id'], 'paper_id': paper_id,
            'parsed_chars': status['parsed_chars'], 'final_score': report.get('overall_score'),
            'groups': safe_groups,
            'paper_issue_count': page.get_by_role('list', name='论文问题列表').locator('li').count(),
            'has_mentor_review': bool((report.get('reflection') or {}).get('mentor_dialogue')),
            'confidence_banner_removed': True, 'citation_false_positives_absent': True,
            'internal_commentary_absent': True, 'downloaded_report_verified': True,
            'paper_issue_filter': filter_audit, 'mentor_paragraph_count': len(mentor_paragraphs),
            'mentor_format_verified': True,
            'elapsed_seconds': round(time.monotonic() - started, 1),
            'page_errors': errors, 'http_failures': http_failures,
        }
        (args.output / 'live-verification.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        assert not errors, errors
        browser.close()


if __name__ == '__main__':
    main()
