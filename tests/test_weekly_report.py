from datetime import date
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from lxml import html
import weekly_report as agent


class ReportTests(unittest.TestCase):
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

    def test_login_redirect_is_not_an_empty_week(self):
        client = agent.Client(persist_session=False)
        with patch.object(client, 'get', return_value=html.fromstring('<html><form>请登录</form></html>')):
            with self.assertRaisesRegex(RuntimeError, '未识别到论文列表'):
                agent.collect(client, 'time series forecasting', date(2026, 11, 2), date(2026, 11, 8))


if __name__ == '__main__':
    unittest.main()
