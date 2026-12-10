# -*- coding: utf-8 -*-
"""pa06 noteskit — turn a research paper into section-aligned, anchored notes.

Three merged modules, standard library only (PDF libraries are optional probes):

    reader    material -> blocks/sections/metadata with p<page>:b<block> locators
    noter     section tree, six fields, knowledge items, Markdown renderer
    contract  anchor verification, dynamic output_contract, result validation
"""
from __future__ import annotations

__version__ = "2.1.0"
