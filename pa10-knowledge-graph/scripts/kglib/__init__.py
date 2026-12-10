# -*- coding: utf-8 -*-
"""kglib — deterministic knowledge-graph building blocks for the pa10 skill.

Modules
    reader    any supplied format -> Paragraph records with verbatim text + offset maps
    inputs    case discovery, material classification, PDF backend probe, source assembly
    lexicon   controlled vocabulary (entity lists, relation verbs, section map)
    extract   entity mentions, relations (explicit patterns only), observations
    align     cross-paper merge decisions with written bases, and explicit refusals
    query     real queries over the built graph, with `no_result` honesty
    contract  unknown output_contract normalisation and conservative filling
    validate  mechanical verification of evidence, merges, conflicts and status honesty
"""
from __future__ import annotations

import sys as _sys

# never leave __pycache__ inside the submitted package (the platform counts every file in it)
_sys.dont_write_bytecode = True

__all__ = ["reader", "inputs", "lexicon", "extract", "align", "query", "contract", "validate"]
