from datetime import date
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from lxml import html
from pypdf import PdfReader
import weekly_report as agent


class ReportTests(unittest.TestCase):
    def test_next_paper_can_start_before_previous_page_is_full(self):
        papers = []
        for i in (1, 2):
            papers.append({'arxiv_id': f'2611.0000{i}', 'title': f'Continuous Layout Paper {i}',
                           'direction': '时间序列预测', 'date': '2026-11-02', 'status': '新提交',
                           'ai_summary': '本文研究时间序列预测，提出了一种改进方法，并通过实验验证。',
                           'abstract_zh': '时间序列预测用于分析历史数据并估计未来变化。' * 28,
                           'url': f'https://arxiv.org/abs/2611.0000{i}'})
        data = {'start': '2026-11-02', 'end': '2026-11-08', 'keyword': 'time series forecasting',
                'date_basis': '按网站日期统计。', 'generated_at': '2026-11-12T09:00:00+08:00',
                'search_url': 'https://www.arxivdaily.com/', 'papers': papers}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / 'report.pdf'
            agent.render(data, output)
            reader = PdfReader(output)
            first_page = reader.pages[0].extract_text()
            self.assertIn('Continuous Layout Paper 1', first_page)
            self.assertIn('Continuous Layout Paper 2', first_page)
            self.assertGreater(len(reader.pages), 1)

    def test_monday_uses_last_calendar_week(self):
        self.assertEqual(agent.previous_week(date(2026, 11, 16)), (date(2026, 11, 9), date(2026, 11, 15)))

    def test_midweek_still_uses_last_calendar_week(self):
        self.assertEqual(agent.previous_week(date(2026, 11, 12)), (date(2026, 11, 2), date(2026, 11, 8)))

    def test_week_across_year_boundary(self):
        self.assertEqual(agent.previous_week(date(2027, 1, 4)), (date(2026, 12, 28), date(2027, 1, 3)))

    def test_cloud_never_reads_or_writes_local_session(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / '.session.dpapi').write_bytes(b'unreadable local session')
            with patch.object(agent, 'ROOT', root), patch.object(agent, 'protect', side_effect=AssertionError('DPAPI called')):
                client = agent.Client(persist_session=False)
                client.save()
            self.assertEqual((root / '.session.dpapi').read_bytes(), b'unreadable local session')

    def test_summary_is_original_site_text(self):
        page = html.fromstring('<section id="paper-summary"><h2>AI总结：</h2><p>网站原有总结。<em>保留完整内容。</em></p></section>')
        self.assertEqual(agent.ai_summary_of(page), '网站原有总结。保留完整内容。')

    def test_missing_summary_does_not_use_abstract(self):
        page = html.fromstring('<section id="paper-abstract-cn"><p>这是摘要，不是总结。</p></section>')
        self.assertEqual(agent.ai_summary_of(page), '')

    def test_website_figure_catalog_and_dynamic_source_are_preserved(self):
        page = html.fromstring('<script id="paper-figure-catalog" type="application/json">{"groups": [], "complete": true, "source_url": "https://arxiv.org/html/2611.12345v1"}</script>')
        self.assertTrue(agent.figure_catalog_of(page)['complete'])
        dynamic = html.fromstring('<span data-paper-figures-source="https://arxiv.org/html/2611.12345"></span>')
        self.assertEqual(agent.figure_catalog_of(dynamic)['source_url'], 'https://arxiv.org/html/2611.12345')
        self.assertEqual(agent.figure_catalog_of(html.fromstring('<p>No pictures.</p>'))['groups'], [])

    def test_login_redirect_is_not_an_empty_week(self):
        client = agent.Client(persist_session=False)
        with patch.object(client, 'get', return_value=html.fromstring('<html><form>请登录</form></html>')):
            with self.assertRaisesRegex(RuntimeError, '未识别到论文列表'):
                agent.collect(client, 'time series forecasting', date(2026, 11, 2), date(2026, 11, 8))


if __name__ == '__main__':
    unittest.main()
