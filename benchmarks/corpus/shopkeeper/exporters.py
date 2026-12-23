"""Export order lines as CSV, JSON or XML. Exporters register themselves by format."""
import abc
import csv
import io
import json

from .money import round_money


class Exporter(abc.ABC):
    registry = {}
    fmt = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.fmt:
            Exporter.registry[cls.fmt] = cls

    @abc.abstractmethod
    def write(self, rows, out):
        """Write (sku, qty, price) rows to the text stream `out`."""

    def render(self, rows):
        out = io.StringIO()
        self.write(rows, out)
        return out.getvalue()


class CsvExporter(Exporter):
    fmt = "csv"

    def write(self, rows, out):
        writer = csv.writer(out)
        writer.writerow(["sku", "qty", "price"])
        writer.writerows(rows)

    def _quote_legacy(self, value):  # expect: dead
        return '"' + str(value).replace('"', '""') + '"'


class JsonExporter(Exporter):
    fmt = "json"

    def write(self, rows, out):
        json.dump([dict(zip(("sku", "qty", "price"), r)) for r in rows], out, cls=MoneyEncoder)


class XmlExporter(Exporter):
    fmt = "xml"

    def write(self, rows, out):
        out.write("<orders>")
        for sku, qty, price in rows:
            out.write(f'<line sku="{sku}" qty="{qty}" price="{price}"/>')
        out.write("</orders>")


class MoneyEncoder(json.JSONEncoder):
    def default(self, o):
        return str(round_money(o))


def export(rows, fmt):
    return Exporter.registry[fmt]().render(rows)


class LegacyExporter:  # expect: dead
    def dump(self, rows):
        return "\n".join(_legacy_line(r) for r in rows)


def _legacy_line(row):  # expect: dead chain
    return "|".join(map(str, row))
