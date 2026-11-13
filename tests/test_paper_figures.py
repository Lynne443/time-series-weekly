from pathlib import Path
import tempfile
import unittest
from io import BytesIO
from PIL import Image
import pymupdf as fitz
from paper_figures import ArxivFetcher, caption_score, html_candidates, pdf_candidates, figure_clip, save_image


class FigureTests(unittest.TestCase):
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

    def test_select_original_framework_instead_of_first_image(self):
        raw = b'''<html><figure id="F1"><img src="motivation.png"/><figcaption>Figure 1: Motivation of our framework.</figcaption></figure>
        <figure id="F2"><img class="ltx_graphics" src="2611.12345v1/architecture.png"/><figcaption>Figure 2: Overall architecture of the proposed model.</figcaption></figure>
        <figure id="T1"><figcaption>Table 1: Architecture comparison.</figcaption></figure></html>'''
        candidates = html_candidates(raw, 'https://arxiv.org/html/2611.12345v1')
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['number'], 'Figure 2')
        self.assertEqual(candidates[0]['images'], ['https://arxiv.org/html/2611.12345v1/architecture.png'])

    def test_vector_framework_crop_preserves_diagram_and_excludes_caption(self):
        with fitz.open() as document:
            page = document.new_page(width=600, height=800)
            page.draw_rect(fitz.Rect(80, 120, 250, 230), color=(0, 0, 1))
            page.draw_rect(fitz.Rect(340, 120, 510, 230), color=(0, 0, 1))
            page.draw_line(fitz.Point(250, 175), fitz.Point(340, 175))
            page.insert_text((90, 150), 'Input block')
            page.insert_text((350, 150), 'Forecast block')
            page.insert_text((65, 255), 'Figure 1: Overall architecture of the proposed forecasting framework.')
            candidates = pdf_candidates(document)
            self.assertEqual(len(candidates), 1)
            clip = figure_clip(page, candidates[0]['caption_rect'])
            self.assertIsNotNone(clip)
            self.assertLessEqual(clip.x0, 80)
            self.assertGreaterEqual(clip.x1, 510)
            self.assertLess(clip.y1, 245)

    def test_text_only_side_labels_are_preserved(self):
        with fitz.open() as document:
            page = document.new_page(width=600, height=800)
            page.draw_rect(fitz.Rect(100, 120, 420, 230), color=(0, 0, 1))
            page.insert_text((430, 190), '(a) frozen')
            page.insert_text((65, 255), 'Figure 1: Overall architecture of the proposed forecasting framework.')
            caption = pdf_candidates(document)[0]
            clip = figure_clip(page, caption['caption_rect'])
            self.assertGreater(clip.x1, 470)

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
