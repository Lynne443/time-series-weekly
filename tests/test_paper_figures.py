from pathlib import Path
import tempfile
import unittest
from io import BytesIO
from PIL import Image
from paper_figures import ArxivFetcher, caption_score, catalog_candidates, website_dynamic_groups, extract_framework, save_image


class FigureTests(unittest.TestCase):
    def test_method_diagrams_without_the_word_architecture(self):
        from pdf_framework import framework_score
        for scorer in (framework_score, caption_score):
            for caption in ('The backbone (gray) and covariate adapter (yellow) of a predictor.',
                            'Training and inference with ExoMend.', 'IRMA forecasting overview.',
                            'Overview of the Native Sparse Time Attention mechanism.',
                            'Flow chart of robust LSTM.'):
                self.assertGreaterEqual(scorer('Figure 2: ' + caption, 'IRMA'), 10, caption)
            for caption in ('Performance of the backbone and adapter.', 'Training and inference costs.',
                            'Overview of attention mechanism results.', 'Dataset overview.'):
                self.assertLess(scorer('Figure 3: ' + caption, 'IRMA'), 10, caption)

    def test_architecture_beats_motivation_and_results(self):
        self.assertGreaterEqual(caption_score('Figure 2: The architecture of our model.'), 10)
        self.assertLess(caption_score('Figure 1: Motivation of the framework.'), 10)
        self.assertLess(caption_score('Figure 3: MSE results for our model.'), 10)
        self.assertLess(caption_score('Figure 3: Architecture ablations averaged across datasets.'), 10)
        self.assertGreaterEqual(caption_score('Figure 2: Overview of Chronos-2.', 'Chronos-2'), 10)
        self.assertLess(caption_score('Figure 7: Relative preference intensity for preprocessing pipelines achieving Top-3 MASE performance. Values show the preference for each architecture.'), 10)
        self.assertLess(caption_score('Figure 13: Cross-architecture, cross-asset contrast at horizon 4.'), 10)
        self.assertLess(caption_score('Figure 1: Overview of the proposed calibration evaluation framework and main empirical findings.'), 10)
        self.assertGreaterEqual(caption_score('Figure 2. Overview of the SyPE-Augmented Transformer architec-'), 10)

    def test_generic_overview_is_not_automatically_a_framework(self):
        self.assertLess(caption_score('Figure 1: Overview of dataset statistics.'), 10)

    def test_website_catalog_selects_framework_and_retains_exact_url(self):
        paper = {'title': 'Example', 'figure_catalog': {'groups': [
            {'label': 'Figure 1', 'caption': 'Motivation of the framework.', 'images': [{'url': 'https://arxiv.org/motivation.png'}]},
            {'label': 'Figure 2', 'caption': 'Overall architecture of the model.', 'images': [{'url': 'https://arxiv.org/framework.png'}]},
            {'label': 'Figure 3', 'caption': 'Forecasting results.', 'images': [{'url': 'https://arxiv.org/results.png'}]}]}}
        candidates = catalog_candidates(paper)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['images'][0]['url'], 'https://arxiv.org/framework.png')

    def test_dynamic_gallery_keeps_group_and_subfigure_order(self):
        raw = b'<figure id="F2"><img class="ltx_graphics" src="a.png"/><img class="ltx_graphics" src="b.png"/><figcaption>Figure 2: Overall architecture.</figcaption></figure>'
        groups = website_dynamic_groups(raw, 'https://arxiv.org/html/2611.12345v1')
        self.assertEqual(groups[0]['label'], 'Figure 2')
        self.assertEqual(len(groups[0]['images']), 2)
        self.assertEqual(groups[0]['images'][0]['url'], 'https://arxiv.org/html/a.png')
        self.assertEqual(groups[0]['original'], 'https://arxiv.org/html/2611.12345v1#F2')

    def test_missing_website_image_does_not_fetch_or_crop_pdf(self):
        class NoRequests:
            def get(self, url):
                raise AssertionError('Must not fetch independent sources: ' + url)
        paper = {'arxiv_id': '2611.12345', 'title': 'Example', 'figure_catalog': {'groups': [], 'complete': True}}
        with tempfile.TemporaryDirectory() as temp:
            result = extract_framework(paper, NoRequests(), temp)
        self.assertEqual(result['status'], 'not_found')

    def test_unrelated_image_host_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaises(ValueError):
                ArxivFetcher(temp).get('https://example.com/unrelated.png')

    def test_transparency_is_flattened_onto_white(self):
        source = Image.new('RGBA', (300, 160), (0, 0, 0, 0))
        source.paste((0, 0, 200, 255), (40, 30, 260, 130))
        buffer = BytesIO()
        source.save(buffer, format='PNG')
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp) / 'diagram.png'
            save_image(buffer.getvalue(), dest)
            with Image.open(dest) as result:
                self.assertEqual(result.mode, 'RGB')
                self.assertEqual(result.getpixel((0, 0)), (255, 255, 255))


if __name__ == '__main__':
    unittest.main()
