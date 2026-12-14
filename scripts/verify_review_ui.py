"""Browser regression for the review UI. API responses are TEST FIXTURES, not real audits."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url', default='http://127.0.0.1:3011')
    parser.add_argument('--output', type=Path, default=Path('reports/ui-redesign'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    markdown = '# 多智能体论文评价研究\n\n## 实验设计\n本研究采用多组对照实验，对模型输出的质量与一致性进行评估。\n\n## 结果\n统计检验与置信区间需进一步补充。'
    report = {
        'overall_score': 86.4, 'paper_id': 'ui-fixture-paper',
        'verdict': '论文研究目标清晰，论证结构完整。实验对照与统计报告仍需补充。',
        'details_by_agent': {
            'logic_agent': {'status': 'SUCCESS', 'score': 92},
            'experiment_agent': {'status': 'SUCCESS', 'score': 78},
            'format_agent': {'status': 'SUCCESS', 'score': 95},
            'citation_agent': {'status': 'SUCCESS', 'score': 84},
        },
        'group_results': [],
        'reflection': {
            'paper_id': 'ui-fixture-paper', 'critical_issues': [],
            'major_issues': [
                {'description': '实验缺少充分的基线对照', 'evidence': '实验章节只报告所提方案的结果。', 'suggestion': '补充代表性基线，并保持相同的数据划分与评价条件。'},
                {'description': '统计检验和置信区间尚未报告', 'evidence': '结果表中仅列出单次运行的指标。', 'suggestion': '报告多次运行的均值、标准差及统计显著性。'},
                {'description': '两组意见针对不同问题，应分别处理。', 'evidence': '审计维度不同'},
            ],
            'minor_issues': [{'description': '部分图表标题格式不一致', 'evidence': '图 2 与图 3 的标题格式不同。', 'suggestion': '统一图题与表题的编号和文字格式。'}],
            'mentor_dialogue': {'conversation': [{'role': 'mentor', 'content': '论文研究问题明确，技术路线与章节结构能够支撑整体论述。\n\n实验部分应优先补充代表性基线，采用一致的数据划分和评价条件，并给出多次运行的统计结果。在此基础上，进一步讨论方法的适用范围与局限。\n\n最后统一图表与引用格式，使研究结论与原文证据形成清晰对应。'}]},
        },
    }
    counters = {'task': 0, 'upload': 0}
    submissions = []
    checks = []
    errors = []
    console_warnings = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1000}, accept_downloads=True)
        page = context.new_page()
        page.on('pageerror', lambda err: errors.append(str(err)))
        page.on('console', lambda msg: console_warnings.append(msg.text) if msg.type in ('warning', 'error') else None)

        # First capture the actual UI with its actual unavailable-service states.
        page.goto(args.url, wait_until='networkidle', timeout=60000)
        expect(page.get_by_role('heading', name='论文评阅', level=1)).to_be_visible()
        expect(page.get_by_role('button', name='开始论文评阅', exact=True)).to_be_disabled()
        page.screenshot(path=str(args.output / 'desktop-idle.png'), full_page=True)
        checks.append('actual idle UI loaded; review disabled without parsed PDF')

        def handle_api(route):
            url = route.request.url
            if url.endswith('/health'):
                route.fulfill(json={'status': 'healthy'})
            elif url.endswith('/upload'):
                counters['upload'] += 1
                route.fulfill(json={'success': True, 'file_name': 'fixture-paper.pdf', 'file_size': 482841, 'file_path': '/test-fixtures/fixture-paper.pdf'})
            elif url.endswith('/convert/from-path'):
                route.fulfill(json={'success': True, 'markdown': markdown})
            elif url.endswith('/api/v1/audit'):
                submissions.append(route.request.post_data_json)
                route.fulfill(json={'request_id': 'ui-fixture-request'})
            elif '/api/v1/task/' in url:
                counters['task'] += 1
                done = counters['task'] > 1
                route.fulfill(json={
                    'overall_status': 'SUCCESS' if done else 'RUNNING',
                    'progress': {'logic_agent': 'SUCCESS', 'experiment_agent': 'SUCCESS' if done else 'RUNNING', 'format_agent': 'SUCCESS', 'citation_agent': 'SUCCESS' if done else 'RUNNING'},
                    **({'aggregated_report': report} if done else {}),
                })
            elif '/api/report/' in url:
                route.fulfill(status=200, content_type='text/markdown', headers={'Content-Disposition': 'attachment; filename="fixture-review.md"'}, body='# UI TEST FIXTURE\nReport download verified.')
            else:
                route.fulfill(status=404, json={'detail': 'Unknown UI fixture endpoint'})

        page.route('**/proxy/**', handle_api)
        page.reload(wait_until='networkidle')
        expect(page.get_by_text('所有服务运行正常', exact=True)).to_be_visible()
        page.get_by_role('button', name='查看服务状态').click()
        expect(page.get_by_role('dialog')).to_be_visible()
        expect(page.get_by_role('dialog').get_by_text('连接正常', exact=True)).to_have_count(8)
        page.get_by_role('button', name='Close', exact=True).click()
        checks.append('service details and close interaction')

        page.get_by_label('选择论文 PDF', exact=True).set_input_files({'name': 'invalid.txt', 'mimeType': 'text/plain', 'buffer': b'not a PDF'})
        expect(page.get_by_text('只支持PDF格式的文件', exact=True)).to_be_visible()
        assert counters['upload'] == 0
        checks.append('invalid file rejected before upload')
        page.get_by_label('选择论文 PDF', exact=True).set_input_files({'name': 'review-fixture.pdf', 'mimeType': 'application/pdf', 'buffer': b'%PDF-1.4 UI TEST FIXTURE'})
        expect(page.get_by_role('button', name='开始论文评阅', exact=True)).to_be_enabled()
        page.screenshot(path=str(args.output / 'fixture-ready.png'), full_page=True)
        page.get_by_role('button', name='开始论文评阅', exact=True).click()
        expect(page.get_by_text('评阅中', exact=True)).to_be_visible()
        page.screenshot(path=str(args.output / 'fixture-running.png'), full_page=True)
        expect(page.get_by_text('86.4', exact=True)).to_be_visible(timeout=15000)
        assert submissions == [{'title': 'fixture-paper', 'content': markdown, 'config': {'enable_mentor_dialogue': True, 'enable_rules': True}}]
        checks.append('formal upload/conversion/audit API contract and score display')

        issue_list = page.get_by_role('list', name='论文问题列表')
        expect(issue_list.locator('li')).to_have_count(3)
        expect(issue_list.get_by_text('两组意见针对不同问题，应分别处理。', exact=True)).to_have_count(0)
        page.get_by_role('button', name='主要问题').click()
        expect(issue_list.locator('li')).to_have_count(2)
        page.get_by_role('button', name='次要问题').click()
        expect(issue_list.locator('li')).to_have_count(1)
        page.get_by_role('button', name='全部问题').click()
        checks.append('two independent Major issues retained; internal arbitration excluded; filters work')

        page.get_by_role('button', name='查看全文').click()
        expect(page.locator('.full-paper-preview')).to_have_text(markdown)
        with page.expect_download() as download_info:
            page.get_by_role('dialog').get_by_role('button', name='下载 Markdown').click()
        assert download_info.value.suggested_filename.endswith('.md')
        page.get_by_role('button', name='Close', exact=True).click()
        with page.expect_download() as download_info:
            page.get_by_role('button', name='下载评估报告').click()
        assert download_info.value.suggested_filename == 'fixture-review.md'
        checks.append('full-text preview, Markdown download and report download')

        page.evaluate("document.activeElement?.blur(); window.scrollTo({top:0,behavior:'instant'})")
        page.locator('.ant-message-notice').last.wait_for(state='hidden', timeout=8000)
        page.screenshot(path=str(args.output / 'fixture-desktop-result.png'), full_page=True)
        for width in (375, 390, 768, 1024, 1440):
            page.set_viewport_size({'width': width, 'height': 900})
            sizes = page.evaluate('({width:innerWidth,document:document.documentElement.scrollWidth})')
            if sizes['document'] > sizes['width']:
                print('overflow_nodes', page.evaluate('Array.from(document.querySelectorAll("body *")).filter(e=>e.getBoundingClientRect().right>innerWidth+.1 && e.getBoundingClientRect().width).map(e=>({tag:e.tagName,cls:e.className,left:e.getBoundingClientRect().left,right:e.getBoundingClientRect().right,width:e.getBoundingClientRect().width})).slice(0,15)'))
                page.screenshot(path=str(args.output / 'overflow-debug.png'), full_page=True)
            assert sizes['document'] <= sizes['width'], sizes
        page.set_viewport_size({'width': 390, 'height': 844})
        page.screenshot(path=str(args.output / 'fixture-mobile-result.png'), full_page=True)
        checks.append('no horizontal overflow at 375, 390, 768, 1024 and 1440 pixels')

        page.get_by_role('button', name='移除论文', exact=True).click()
        expect(page.get_by_role('button', name='开始论文评阅', exact=True)).to_be_disabled()
        expect(page.get_by_text('86.4', exact=True)).to_have_count(0)
        page.screenshot(path=str(args.output / 'mobile-idle.png'), full_page=True)
        checks.append('reset clears paper, result and review availability')
        assert not errors, errors
        (args.output / 'browser-verification.json').write_text(json.dumps({
            'fixture_notice': 'Result-state verification uses isolated API test fixtures, not a real model audit.',
            'checks': checks, 'page_errors': errors, 'console_warnings': console_warnings,
            'request_counts': counters,
        }, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'passed': len(checks), 'page_errors': errors, 'requests': counters}, ensure_ascii=False))
        browser.close()


if __name__ == '__main__':
    main()
