"""Shared engine for the finance projects.

Three rules hold everywhere in this package:
1. Every number keeps the place it came from (file, page or cell, position).
2. Arithmetic is done in `decimal.Decimal`, never in float and never by an AI model.
3. AI is optional. Nothing here needs a model or a network connection.
"""
__version__ = "0.1.0"
