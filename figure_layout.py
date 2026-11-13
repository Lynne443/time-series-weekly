"""A single original diagram that can shrink moderately to use remaining space."""
from PIL import Image
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Flowable, Paragraph


class FrameworkFigure(Flowable):
    def __init__(self, path, label, provenance, label_style, source_style):
        super().__init__()
        self.path = str(path)
        with Image.open(path) as image:
            self.pixel_width, self.pixel_height = image.size
        self.label = Paragraph(label, label_style)
        self.provenance = Paragraph(provenance, source_style)

    def wrap(self, available_width, available_height):
        self.width = available_width
        _, self.label_height = self.label.wrap(available_width, 1000)
        _, self.source_height = self.provenance.wrap(available_width, 1000)
        ratio = min(available_width / self.pixel_width, 380 / self.pixel_height)
        preferred_height = self.pixel_height * ratio
        overhead = self.label_height + self.source_height + 20
        # Leave the original figure intact; reduce at most 30% to avoid a large gap.
        if overhead + preferred_height*.7 <= available_height < overhead + preferred_height:
            ratio = (available_height - overhead - 1) / self.pixel_height
        self.image_width = self.pixel_width * ratio
        self.image_height = self.pixel_height * ratio
        self.height = overhead + self.image_height
        return self.width, self.height

    def draw(self):
        self.label.drawOn(self.canv, 0, self.height-self.label_height)
        self.canv.drawImage(ImageReader(self.path), (self.width-self.image_width)/2,
                            self.source_height+10, width=self.image_width,
                            height=self.image_height, mask='auto')
        self.provenance.drawOn(self.canv, 0, 0)
