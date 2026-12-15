from datetime import date
import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from lxml import html
from pypdf import PdfReader
from PIL import Image
from paper_figures import select_illustrated
import weekly_report as agent


class ReportTests(unittest.TestCase):
    def test_arxiv_index_uses_site_date_for_new_and_utc_for_revisions(self):
        def row(aid, day, cat='cs.LG'):
            return (f'<entry><id>http://arxiv.org/abs/{aid}</id><updated>{day}T18:00:00Z</updated>'
                    f'<category term="{cat}"/><title>Time Series Forecasting</title>'
                    '<summary>Time series forecasting using a neural network.</summary></entry>')
        def page(start, entries):
            return (f'<feed xmlns="http://www.w3.org/2005/Atom"><startIndex>{start}</startIndex>'
                    f'<totalResults>5</totalResults>{entries}</feed>').encode()
        index = unittest.mock.Mock()
        index.get.side_effect = [
            page(0, row('2612.00001v2', '2026-12-09') + row('2612.00002v1', '2026-12-08', 'cs.CV')),
            page(2, row('2612.00003v1', '2026-12-04') + row('2612.00004v2', '2026-12-04') +
                 row('2612.00005v1', '2026-12-01'))]
        client = agent.Client(persist_session=False)
        detail = html.fromstring('<div><time class="paper-reader-published" datetime="2026-12-07"/>'
                                 '<section id="paper-summary"><p>时序预测</p></section>'
                                 '<div id="paper-abstract-cn"><p class="paper-reader-abstract">' +
                                 '测试时间序列预测。' * 5 + '</p></div></div>')
        with patch.object(client, 'get', return_value=detail) as get:
            data = agent.collect(client, ['time series', '时序'], date(2026, 12, 7), date(2026, 12, 13),
                                 ['cs.LG'], index=index)
        self.assertEqual(get.call_count, 2)
        self.assertEqual([(p['arxiv_id'], p['date']) for p in data['papers']],
                         [('2612.00001', '2026-12-09'), ('2612.00003', '2026-12-07')])
        self.assertIn('start=2', data['searches'][1]['url'])

    def test_busy_search_retries_then_splits_week_without_skipping_dates(self):
        client = agent.Client(persist_session=False)
        calls = []

        def busy(url):
            params = parse_qs(urlparse(url).query)
            start, end = params['date_from'][0], params['date_to'][0]
            calls.append((start, end))
            if len(calls) == 1:
                raise agent.HTTPError(url, 503, 'busy', {}, None)
            meta = {'arxiv_id': start, 'updated': start, 'categories': ['cs.LG'],
                    'arxiv_url': 'https://arxiv.org/abs/' + start}
            return html.fromstring('<div><article class="paper-card"><h2><a>Title</a></h2>'
                                   f'<script data-paper-share-json>{json.dumps(meta)}</script></article></div>')

        with patch.object(client, 'get', side_effect=busy):
            full, papers = agent.search_papers(client, 'time series', 'cs.LG', date(2026, 12, 7), date(2026, 12, 13))
        self.assertEqual(calls, [('2026-12-07', '2026-12-13'), ('2026-12-07', '2026-12-10'),
                                 ('2026-12-11', '2026-12-13')])
        self.assertEqual(set(papers), {'2026-12-07', '2026-12-11'})
        self.assertIn('date_to=2026-12-13', full)
        with patch.object(client, 'get', side_effect=agent.HTTPError(full, 503, 'busy', {}, None)):
            with self.assertRaises(agent.HTTPError):
                agent.search_papers(client, 'time series', 'cs.LG', date(2026, 12, 7), date(2026, 12, 7))

    def test_get_honors_server_retry_delay(self):
        client = agent.Client(persist_session=False)
        failure = agent.HTTPError(agent.BASE, 503, 'busy', {'Retry-After': '11'}, None)
        with patch.object(client.opener, 'open', side_effect=failure) as request, patch.object(agent.time, 'sleep') as wait:
            with self.assertRaises(agent.HTTPError):
                client.get(agent.BASE)
        self.assertEqual(request.call_count, 5)
        wait.assert_any_call(11)

    def test_rank_filters_other_targets_and_prioritizes_direct_forecasting(self):
        titles = ['Stream Occupancy Forecasting', 'Forecasting Seismic Wavefields with Flow Matching',
                  'Traffic Forecasting', 'Event Forecasting', 'Long-Term Time-Series Forecasting']
        data = {'papers': [dict(title=t, date='2026-12-04', arxiv_id=str(i),
                                abstract_en='We forecast future values.', abstract_zh='预测未来数值。')
                           for i, t in enumerate(titles)]}
        agent.rank_candidates(data)
        self.assertEqual([p['title'] for p in data['papers']], [titles[-1], titles[2]])

    def test_shortlist_skips_bad_images_and_backfills_to_target(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = Image.new('RGB', (300, 160), 'white')
            image.save(root / 'blank.png')
            image.paste('black', (30, 30, 150, 70))
            image.save(root / 'diagram.png')
            (root / 'invalid.png').write_bytes(b'broken')
            def candidate(index, path):
                return {'arxiv_id': index, 'framework_figure': {
                    'status': 'available', 'source_url': 'https://arxiv.org/', 'path': path}}

            data = {'papers': [{}, candidate(-1, 'missing.png'), candidate(-2, 'blank.png'),
                               candidate(-3, 'invalid.png')] + [candidate(i, 'diagram.png') for i in range(35)]}
            select_illustrated(data, root, 25)
            self.assertEqual([p['arxiv_id'] for p in data['papers']], list(range(25)))
            self.assertEqual(data['figure_counts'], {'available': 25})
            with self.assertRaises(RuntimeError):
                select_illustrated({'papers': [{}]}, root, 25)

    def test_forecast_screen_uses_title_and_bilingual_abstract(self):
        cases = [
            ('Time-Series Forecasting With Transformers', '', '', True),
            ('Learning From Industrial Sensors', 'We predict future values from historical measurements.', '', True),
            ('HydroNet', '', '本文提出了一种多步径流预测方法。', True),
            ('Traffic Forecasting Under Distribution Shift', '', '', True),
            ('Event Forecasting from Social Media', 'We use time series to forecast events.', '', False),
            ('A Framework for Video Prediction', '', '我们把视频帧视为时间序列并预测未来帧。', False),
            ('Forecasting Temporal Knowledge Graphs', '', '本研究对时序知识图谱进行预测。', False),
            ('Time Series Classification with Augmentation', 'Time series forecasting is another common task.', '', False),
        ]
        for title, en, zh, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(agent.is_relevant(title, en, zh), expected)

    def test_cross_listed_results_are_screened_once(self):
        ai = 'cs.AI'
        lg = 'cs.LG'
        queries = []
        details = []

        def server(url):
            parsed = urlparse(url)
            if parsed.path == '/':
                params = parse_qs(parsed.query)
                queries.append((params['q'][0], params['category'][0]))
                if params['q'] == ['时序']:
                    return html.fromstring('<div class="directory-count-value"><strong>0</strong></div>')
                cards = []
                for aid, title in [('2611.00001', 'Time Series Forecasting'), ('2611.00002', 'Video Forecasting')]:
                    meta = {'arxiv_id': aid, 'updated': '2026-11-05', 'categories': [ai, lg],
                            'arxiv_url': 'https://arxiv.org/abs/' + aid}
                    cards.append(f'<article class="paper-card"><h2><a>{title}</a></h2>'
                                 f'<script data-paper-share-json>{json.dumps(meta)}</script></article>')
                return html.fromstring('<div>' + ''.join(cards) + '</div>')
            aid = parsed.path.rsplit('/', 1)[-1]
            details.append(aid)
            summary = '<section id="paper-summary"><p>网站 AI 总结</p></section>' if aid.endswith('1') else ''
            return html.fromstring('<div id="paper-abstract-cn"><p class="paper-reader-abstract">'
                                   '本文研究预测任务，详细介绍模型、训练方法和实验结果，并与已有方法比较。'
                                   '</p></div>' + summary)

        client = agent.Client(persist_session=False)
        with patch.object(client, 'get', side_effect=server):
            data = agent.collect(client, ['time series', '时序'], date(2026, 11, 2), date(2026, 11, 8), [ai, lg])
        self.assertEqual(queries, [('time series', 'subcat:cs.AI'), ('time series', 'subcat:cs.LG'),
                                   ('时序', 'subcat:cs.AI'), ('时序', 'subcat:cs.LG')])
        self.assertEqual(details, ['2611.00001', '2611.00002'])
        self.assertEqual([p['arxiv_id'] for p in data['papers']], ['2611.00001'])
        self.assertEqual([p['arxiv_id'] for p in data['excluded_papers']], ['2611.00002'])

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
