#!/usr/bin/env python3
"""Render a five-minute project check-in deck as one offline HTML file, using only the Python standard library."""
import argparse
import base64
import html
import json
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

VERSION = '2.10.0'
KINDS = ('status', 'visual', 'usage', 'decision', 'question', 'mock', 'research')
INFO_KINDS = ('status', 'visual', 'usage')
# Slides that ask the director for something. Each one counts as weighing in, so it breaks a run of information slides.
CALL_KINDS = ('decision', 'question', 'mock', 'research')
TIMINGS = ('made', 'upcoming')
REVERSIBILITY = ('cheap', 'costly', 'one-way')
STATES = ('done', 'moving', 'blocked', 'dropped', 'risk')
# What a finding on a usage slide is: a metric rising, falling or flat, a surprise, a hole in the data, or a blocker.
USAGE_STATES = ('up', 'down', 'flat', 'surprise', 'data-gap', 'blocked')
# Where the project stands against its goal. The first four need data and a goal; the last two are the honest fallbacks.
GOAL_STATUS = ('on-track', 'at-risk', 'off-track', 'too-early')
USAGE_STATUS = GOAL_STATUS + ('no-goal', 'no-data', 'unreachable')
NO_USAGE = ('no-data', 'unreachable')
# Where a roadmap step stands, and how sure we are that the mission is the one the director wants.
ROADMAP_STATES = ('done', 'now', 'next', 'later')
CLARITY = ('confirmed', 'inferred', 'unclear')
CLARITY_LABELS = {'confirmed': 'Confirmed by you', 'inferred': 'My reading. Confirm?', 'unclear': 'Unclear. I need you'}
# A mock gets one of three fixed reactions, so every deck asks for feedback the same way.
REACTIONS = ('Build it', 'Change it', 'Not now')
STATUS_LABELS = {'on-track': 'On track', 'at-risk': 'At risk', 'off-track': 'Off track', 'too-early': 'Too early to tell', 'no-goal': 'No goal set', 'no-data': 'No usage data', 'unreachable': 'Usage not read'}
VISUALS = ('image', 'gallery', 'slider', 'bars', 'line', 'stats', 'goal', 'flow', 'compare', 'code')
TONES = ('good', 'bad', 'neutral')
SECONDS = {'cover': 20, 'status': 25, 'visual': 25, 'usage': 30, 'decision': 40, 'question': 30, 'mock': 35, 'research': 40, 'close': 20}
MAX_DECISIONS = 5
MAX_QUESTIONS = 3
MAX_MOCKS = 2
# A check-in is short unless the director asks for the full one: six slides in about three minutes, or twelve in about six.
LENGTHS = {'short': dict(slides=6, soft=None, hard=250), 'full': dict(slides=12, soft=330, hard=420)}
MAX_POINTS = 3
MAX_ASKS = 3
MOCK_VISUALS = ('image', 'gallery', 'slider')
MAX_INFO_RUN = 2
# Reader-facing words allowed per field, by shape. A director reads a slide in about twenty seconds, so every
# sentence is short and the picture carries the rest. Over the cap is an error, not a warning: cut words, never the font.
WORDS = {
    'deck': {'headline': 18, 'what_it_is': 20},
    'mission': {'statement': 20},
    'milestone': {'label': 5},
    'usage_summary': {'goal': 16},
    'source': {'name': 6},
    'metric': {'value': 3, 'label': 5},
    'status': {'title': 10, 'lede': 22, 'why': 16, 'say': 35},
    'visual': {'title': 10, 'lede': 22, 'why': 16, 'say': 35},
    'usage': {'title': 10, 'lede': 22, 'why': 16, 'say': 35, 'data_from': 10},
    'point': {'text': 10},
    'decision': {'question': 14, 'context': 28, 'recommendation': 20, 'default': 14, 'reversibility_note': 10, 'needed_by': 6, 'say': 35},
    'option': {'label': 5, 'consequence': 14},
    'question': {'question': 14, 'context': 28, 'default': 14, 'needed_by': 6, 'say': 35},
    'mock': {'title': 10, 'lede': 20, 'why': 16, 'cost': 6, 'default': 10, 'say': 35},
    'research': {'title': 10, 'lede': 20, 'default': 12, 'say': 35},
    'ask': {'who': 5, 'question': 16, 'learn': 14, 'how': 8},
    'image': {'caption': 16}, 'gallery': {'caption': 16}, 'slider': {'caption': 16}, 'code': {'caption': 16},
    'bars': {'question': 12, 'caption': 16}, 'line': {'question': 12, 'caption': 16}, 'stats': {'caption': 16},
    'goal': {'metric': 6, 'by': 4, 'caption': 16}, 'flow': {'caption': 16}, 'compare': {'caption': 16},
    'picture': {'label': 3}, 'bar': {'label': 5}, 'series': {'label': 4}, 'stat': {'value': 3, 'label': 6, 'change': 6},
    'step': {'label': 5, 'detail': 8}, 'side': {'label': 3, 'text': 20}, 'link': {'label': 20},
}
# Words a slide may put in front of the director in total, across its prose, points, options and asks. Visual labels are capped above instead.
SLIDE_WORDS = {'status': 80, 'visual': 50, 'usage': 80, 'decision': 120, 'question': 85, 'mock': 70, 'research': 130}
PROSE = ('title', 'lede', 'why', 'question', 'context', 'recommendation', 'default', 'reversibility_note', 'needed_by', 'cost', 'data_from')
IMAGE_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp', '.svg': 'image/svg+xml'}
SLUG = r'[a-z0-9]+(?:-[a-z0-9]+)*'
# Every field the renderer reads. Anything else is refused, so no agent can smuggle in its own styling or layout,
# and a misspelled field fails loudly instead of silently vanishing from the deck.
INFO_FIELDS = {'kind', 'title', 'lede', 'why', 'say', 'evidence', 'seconds', 'visual'}
FIELDS = {
    'deck': {'project', 'project_id', 'window', 'length', 'what_it_is', 'mission', 'headline', 'hero', 'metrics', 'usage', 'gaps', 'slides', 'next',
             'schema_version', 'deck_id', 'created_at', 'skill_version', 'seconds'},
    'usage_summary': {'status', 'goal', 'sources', 'searched'},
    'mission': {'statement', 'roadmap', 'clarity', 'source'},
    'milestone': {'label', 'state', 'when'},
    'source': {'name', 'as_of', 'url'},
    'status': INFO_FIELDS | {'points'},
    'visual': INFO_FIELDS,
    'usage': INFO_FIELDS | {'points', 'data_from'},
    'decision': {'kind', 'id', 'timing', 'question', 'context', 'options', 'current', 'recommended', 'recommendation', 'default',
                 'reversibility', 'reversibility_note', 'needed_by', 'evidence', 'say', 'seconds'},
    'question': {'kind', 'id', 'question', 'context', 'suggestions', 'default', 'needed_by', 'visual', 'evidence', 'say', 'seconds'},
    'mock': {'kind', 'id', 'title', 'lede', 'visual', 'why', 'cost', 'default', 'evidence', 'say', 'seconds'},
    'research': {'kind', 'id', 'title', 'lede', 'asks', 'default', 'evidence', 'say', 'seconds'},
    'ask': {'who', 'question', 'learn', 'how'},
    'image': {'type', 'src', 'alt', 'caption'},
    'gallery': {'type', 'images', 'caption'},
    'slider': {'type', 'before', 'after', 'caption'},
    'bars': {'type', 'question', 'unit', 'bars', 'caption'},
    'line': {'type', 'question', 'unit', 'x', 'series', 'caption'},
    'stats': {'type', 'stats', 'caption'},
    'goal': {'type', 'metric', 'current', 'target', 'baseline', 'projected', 'unit', 'by', 'status', 'caption'},
    'flow': {'type', 'steps', 'caption'},
    'compare': {'type', 'before', 'after', 'caption'},
    'code': {'type', 'text', 'caption'},
    'picture': {'src', 'alt', 'label'},
    'bar': {'label', 'value', 'highlight'},
    'series': {'label', 'values'},
    'stat': {'value', 'label', 'change', 'tone'},
    'step': {'label', 'detail', 'state'},
    'side': {'label', 'text'},
    'point': {'text', 'state', 'url'},
    'option': {'label', 'consequence'},
    'metric': {'value', 'label'},
    'link': {'label', 'url'},
}
# Insider shorthand that a director without the context would have to ask about. Warn, don't fail.
JARGON = [
    (re.compile(r'\b(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{7,40}\b'), 'a commit hash'),
    (re.compile(r'`[^`]+`'), 'code in backticks'),
    (re.compile(r'(?<![\w/:.])(?:[\w.-]+/)+[\w.-]+\.\w{1,5}\b'), 'a file path'),
    (re.compile(r'\b[a-z]+(?:_[a-z0-9]+)+\b'), 'a code identifier'),
]


def esc(value):
    return html.escape(str(value), quote=True)


def text(obj, field, label, required=True):
    value = obj.get(field, '')
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f'{label} needs {field} as a nonempty string.' if required else f'{label} {field} must be a string.')
    return value


def words(value):
    return len(str(value).split())


def known(obj, shape, label):
    """Refuse fields the renderer does not know, and prose longer than the director reads in twenty seconds."""
    extra = sorted(set(obj) - FIELDS[shape])
    if extra:
        raise ValueError(f'{label} has fields the renderer does not know: {", ".join(extra)}. The look is fixed; see references/components.md for what each component takes.')
    for field, cap in WORDS.get(shape, {}).items():
        if isinstance(obj.get(field), str) and words(obj[field]) > cap:
            raise ValueError(f'{label} {field} is {words(obj[field])} words; keep it to {cap}. Cut words, not the font size. Detail goes in evidence or the voiceover.')


def slide_words(slide):
    """Every word the director reads on a slide, apart from the visual's own labels and the hidden voiceover."""
    total = sum(words(slide.get(f, '')) for f in PROSE)
    total += sum(words(p['text']) for p in slide.get('points', []))
    total += sum(words(o['label']) + words(o['consequence']) for o in slide.get('options', []))
    total += sum(words(x) for x in slide.get('suggestions', []))
    total += sum(words(a['who']) + words(a['question']) + words(a['learn']) + words(a['how']) for a in slide.get('asks', []))
    total += words((slide.get('visual') or {}).get('caption', ''))
    return total


def number(value):
    return type(value) in (int, float)


def num(value):
    """A number as a person reads it: thousands separated, no trailing zeros, never scientific notation."""
    if float(value).is_integer():
        return f'{int(value):,}'
    return f'{value:,.2f}'.rstrip('0').rstrip('.')


def with_unit(value, unit):
    return num(value) + ('' if not unit else unit if unit.startswith('%') else ' ' + unit)


def check_url(url, label):
    if not re.match(r'https?://', url):
        raise ValueError(f'{label} link must be an http(s) URL.')


def check_links(items, label):
    if not isinstance(items, list):
        raise ValueError(f'{label} evidence must be a list.')
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f'{label} evidence entries must be objects.')
        known(item, 'link', f'{label} evidence')
        text(item, 'label', f'{label} evidence')
        if item.get('url'):
            check_url(item['url'], label)


def inline_image(src, base):
    if src.startswith('data:image/') or src.startswith('https://'):
        return src
    path = Path(src).expanduser()
    path = path if path.is_absolute() else (base / path).resolve()
    kind = IMAGE_TYPES.get(path.suffix.lower())
    if not kind or not path.is_file():
        raise ValueError(f'Image not found or not a supported type: {src}')
    return f'data:{kind};base64,' + base64.b64encode(path.read_bytes()).decode()


def picture(image, label, base):
    if not isinstance(image, dict):
        raise ValueError(f'{label} images must be objects.')
    known(image, 'picture', label)
    image['src'] = inline_image(text(image, 'src', label), base)
    text(image, 'alt', label)
    text(image, 'label', label)


def validate_visual(visual, label, base):
    if not isinstance(visual, dict) or visual.get('type') not in VISUALS:
        raise ValueError(f'{label} needs a visual with type in {VISUALS}.')
    kind = visual['type']
    known(visual, kind, f'{label} {kind}')
    if kind == 'image':
        visual['src'] = inline_image(text(visual, 'src', label), base)
        text(visual, 'alt', label)
    elif kind == 'gallery':
        images = visual.get('images')
        if not isinstance(images, list) or not 2 <= len(images) <= 3:
            raise ValueError(f'{label} gallery needs 2 or 3 images, for example before and after.')
        for image in images:
            picture(image, f'{label} gallery image', base)
    elif kind == 'slider':
        for side in ('before', 'after'):
            picture(visual.get(side), f'{label} slider {side}', base)
    elif kind == 'bars':
        text(visual, 'question', label)
        text(visual, 'unit', label, required=False)
        bars = visual.get('bars')
        if not isinstance(bars, list) or not 2 <= len(bars) <= 6:
            raise ValueError(f'{label} bars needs 2 to 6 bars.')
        for bar in bars:
            if not isinstance(bar, dict):
                raise ValueError(f'{label} bars must be objects.')
            known(bar, 'bar', f'{label} bar')
            text(bar, 'label', f'{label} bar')
            if not number(bar.get('value')) or bar['value'] < 0:
                raise ValueError(f'{label} bar value must be a number of zero or more.')
        if not any(b['value'] > 0 for b in bars):
            raise ValueError(f'{label} bars need at least one value above zero.')
    elif kind == 'line':
        text(visual, 'question', label)
        text(visual, 'unit', label, required=False)
        xs = visual.get('x')
        if not isinstance(xs, list) or not 2 <= len(xs) <= 12 or not all(isinstance(x, str) and x.strip() for x in xs):
            raise ValueError(f'{label} line needs x as 2 to 12 labels, such as dates or week names.')
        series = visual.get('series')
        if not isinstance(series, list) or not 1 <= len(series) <= 3:
            raise ValueError(f'{label} line needs 1 to 3 series; more than three lines is unreadable on a slide.')
        for line in series:
            if not isinstance(line, dict):
                raise ValueError(f'{label} line series must be objects.')
            known(line, 'series', f'{label} line series')
            text(line, 'label', f'{label} line series')
            values = line.get('values')
            if not isinstance(values, list) or len(values) != len(xs) or not all(v is None or number(v) for v in values):
                raise ValueError(f'{label} line series values must be one number (or null for a gap) per x label.')
            if all(v is None for v in values):
                raise ValueError(f'{label} line series needs at least one value.')
    elif kind == 'stats':
        stats = visual.get('stats')
        if not isinstance(stats, list) or not 1 <= len(stats) <= 4:
            raise ValueError(f'{label} stats needs 1 to 4 numbers.')
        for stat in stats:
            if not isinstance(stat, dict):
                raise ValueError(f'{label} stats must be objects.')
            known(stat, 'stat', f'{label} stat')
            text(stat, 'value', f'{label} stat')
            text(stat, 'label', f'{label} stat')
            text(stat, 'change', f'{label} stat', required=False)
            if stat.get('tone', 'neutral') not in TONES:
                raise ValueError(f'{label} stat tone must be one of {TONES}.')
    elif kind == 'goal':
        text(visual, 'metric', label)
        for field in ('unit', 'by'):
            text(visual, field, label, required=False)
        for field in ('current', 'target', 'baseline', 'projected'):
            if field in visual and not number(visual[field]) or field in ('current', 'target') and field not in visual:
                raise ValueError(f'{label} goal needs {field} as a number' + ('.' if field in ('current', 'target') else ' when given.'))
        if visual['target'] == visual.get('baseline', 0):
            raise ValueError(f'{label} goal target must differ from its baseline (0 unless given).')
        if visual.get('status') not in GOAL_STATUS:
            raise ValueError(f'{label} goal status must be one of {GOAL_STATUS}.')
    elif kind == 'flow':
        steps = visual.get('steps')
        if not isinstance(steps, list) or not 2 <= len(steps) <= 6:
            raise ValueError(f'{label} flow needs 2 to 6 steps.')
        for step in steps:
            if not isinstance(step, dict):
                raise ValueError(f'{label} flow steps must be objects.')
            known(step, 'step', f'{label} step')
            text(step, 'label', f'{label} step')
            text(step, 'detail', f'{label} step', required=False)
            if step.get('state', 'done') not in STATES:
                raise ValueError(f'{label} step state must be one of {STATES}.')
    elif kind == 'compare':
        for side in ('before', 'after'):
            if not isinstance(visual.get(side), dict):
                raise ValueError(f'{label} compare needs {side}.')
            known(visual[side], 'side', f'{label} {side}')
            text(visual[side], 'label', f'{label} {side}')
            text(visual[side], 'text', f'{label} {side}')
    else:
        text(visual, 'text', label)
        if len(visual['text'].splitlines()) > 18:
            raise ValueError(f'{label} code is too long for a slide; trim it to 18 lines.')
    text(visual, 'caption', label, required=False)


def validate(data, base=Path('.')):
    if not isinstance(data, dict):
        raise ValueError('Deck must be an object.')
    known(data, 'deck', 'Deck')
    for field in ('project', 'project_id', 'window', 'headline'):
        text(data, field, 'Deck')
    text(data, 'what_it_is', 'Deck', required=False)
    if data.get('hero') is not None:
        hero = data['hero']
        if not isinstance(hero, dict) or hero.get('type', 'image') != 'image':
            raise ValueError('hero must be an image visual.')
        hero.setdefault('type', 'image')
        validate_visual(hero, 'Cover hero', base)
    if not re.fullmatch(SLUG, data['project_id']):
        raise ValueError('project_id must be a lowercase kebab-case slug.')
    for field in ('gaps', 'next'):
        values = data.get(field, [])
        if not isinstance(values, list) or not all(isinstance(x, str) and x.strip() for x in values):
            raise ValueError(f'{field} must be a list of nonempty strings.')
    if not data.get('next'):
        raise ValueError('next must say what you keep working on while the calls are open.')
    if len(data['next']) > 4 or any(words(x) > 12 for x in data['next']):
        raise ValueError('next is at most four items of twelve words each.')
    if len(data.get('gaps', [])) > 5 or any(words(x) > 12 for x in data.get('gaps', [])):
        raise ValueError('gaps is at most five items of twelve words each.')
    metrics = data.get('metrics', [])
    if not isinstance(metrics, list) or len(metrics) > 4:
        raise ValueError('metrics must be a list of at most four entries.')
    for metric in metrics:
        if not isinstance(metric, dict):
            raise ValueError('Each metric must be an object.')
        known(metric, 'metric', 'Metric')
        text(metric, 'value', 'Metric')
        text(metric, 'label', 'Metric')
    mission = validate_mission(data.get('mission'))
    usage = validate_usage(data.get('usage'))
    slides = data.get('slides')
    length = data.setdefault('length', 'short')
    if length not in LENGTHS:
        raise ValueError(f'length must be one of {tuple(LENGTHS)}.')
    limit = LENGTHS[length]
    if not isinstance(slides, list) or not 3 <= len(slides) <= limit['slides']:
        raise ValueError(f'slides must be a list of 3 to {limit["slides"]} content slides for a {length} check-in.' + (' Keep the slides that carry a call or the news, or set length to full when the director asked for the long version.' if length == 'short' else ''))
    ids, warnings, run, first_call = set(), [], 0, None
    total = SECONDS['cover'] + SECONDS['close']
    for number, slide in enumerate(slides, 1):
        label = f'Slide {number}'
        if not isinstance(slide, dict) or slide.get('kind') not in KINDS:
            raise ValueError(f'{label} needs kind in {KINDS}.')
        kind = slide['kind']
        known(slide, kind, label)
        seconds = slide.setdefault('seconds', SECONDS[kind])
        if type(seconds) is not int or not 10 <= seconds <= 90:
            raise ValueError(f'{label} seconds must be a whole number from 10 to 90.')
        total += seconds
        text(slide, 'say', label, required=False)
        if kind in CALL_KINDS:
            {'decision': validate_decision, 'question': validate_question, 'mock': validate_mock, 'research': validate_research}[kind](slide, label, ids, base)
            first_call = first_call or number
            run = 0
            continue
        run += 1
        if run > MAX_INFO_RUN:
            raise ValueError(f'{label} makes {run} information slides in a row; interleave a decision so the director can weigh in.')
        text(slide, 'title', label)
        text(slide, 'lede', label)
        text(slide, 'why', label, required=False)
        check_links(slide.get('evidence', []), label)
        if not isinstance(slide.get('visual'), dict):
            raise ValueError(f'{label} has no picture. Every information slide carries a visual: a screenshot, a before and after, or a chart drawn from its numbers (stats, bars, goal, flow or compare).')
        if kind in ('status', 'usage'):
            states = USAGE_STATES if kind == 'usage' else STATES
            default_state = states[0]
            if kind == 'usage':
                text(slide, 'data_from', label)
            points = slide.get('points', [])
            if not isinstance(points, list) or len(points) > MAX_POINTS:
                raise ValueError(f'{label} points must be a list of at most {MAX_POINTS}. Keep the ones that change what the director does; the rest goes in evidence.')
            for point in points:
                if not isinstance(point, dict):
                    raise ValueError(f'{label} points must be objects.')
                known(point, 'point', f'{label} point')
                text(point, 'text', f'{label} point')
                if point.get('state', default_state) not in states:
                    raise ValueError(f'{label} point state must be one of {states}.')
                if point.get('url'):
                    check_url(point['url'], label)
        validate_visual(slide['visual'], label, base)
    for number, slide in enumerate(slides, 1):
        if slide_words(slide) > SLIDE_WORDS[slide['kind']]:
            raise ValueError(f'Slide {number} puts {slide_words(slide)} words in front of the director; a {slide["kind"]} slide holds {SLIDE_WORDS[slide["kind"]]}. Cut to one idea and let the picture carry it.')
    decisions = sum(s['kind'] == 'decision' for s in slides)
    questions = sum(s['kind'] == 'question' for s in slides)
    if first_call is None:
        raise ValueError('A check-in needs at least one decision or question slide.')
    if first_call > 3:
        raise ValueError('Put the first decision or question within the first three slides.')
    if decisions > MAX_DECISIONS:
        raise ValueError(f'Keep a check-in to at most {MAX_DECISIONS} decisions.')
    if questions > MAX_QUESTIONS:
        raise ValueError(f'Keep a check-in to at most {MAX_QUESTIONS} open questions; turn the rest into decisions with options.')
    if sum(s['kind'] == 'mock' for s in slides) > MAX_MOCKS:
        raise ValueError(f'Show at most {MAX_MOCKS} mocks; pick the ones whose answer changes what gets built next.')
    if sum(s['kind'] == 'research' for s in slides) > 1:
        raise ValueError('Put every question for users on one research slide.')
    if mission['clarity'] != 'confirmed':
        calls = [s for s in slides if s['kind'] in CALL_KINDS]
        if calls[0]['kind'] != 'question' or calls[0]['id'] != 'mission':
            raise ValueError('The mission is not confirmed, so make the first call a question slide with id mission asking the director to confirm or correct it.')
    usage_slides = sum(s['kind'] == 'usage' for s in slides)
    if usage['status'] in NO_USAGE and usage_slides:
        raise ValueError('A usage slide needs usage data. With status no-data, say so on the cover and propose how to start measuring.')
    if usage['status'] not in NO_USAGE and not usage_slides:
        raise ValueError('Usage data was found, so give it a usage slide: adoption, what stands out, data problems, and progress toward the goal.')
    if not usage.get('goal') and not questions:
        raise ValueError('There is no goal yet, so ask for one: add a question slide asking which number would tell you this is working.')
    goals = [s for s in slides if (s.get('visual') or {}).get('type') == 'goal']
    if usage['status'] in GOAL_STATUS and not goals:
        warnings.append('Usage is tracked against a goal but no slide shows it. Add a goal visual to the usage slide.')
    if total > limit['hard']:
        raise ValueError(f'The deck runs about {total} seconds; a {length} check-in fits in {limit["hard"]}. Cut a slide.')
    if limit['soft'] and total > limit['soft']:
        warnings.append(f'The deck runs about {total} seconds, past the {limit["soft"] // 60}-minute target.')
    # A short deck picks its slides; only the full one is nudged to cover every kind.
    if length == 'full':
        timings = {s['timing'] for s in slides if s['kind'] == 'decision'}
        for timing in TIMINGS:
            if timing not in timings:
                warnings.append(f'No {timing} decision. Fine if the evidence has none; do not invent one.')
        if not any(s['kind'] == 'visual' for s in slides):
            warnings.append('No visual slide shows what the work looks like.')
        if not any(s['kind'] == 'mock' for s in slides):
            warnings.append('No mock. Show one feature or design change you would build next and ask for a reaction.')
        if not any(s['kind'] == 'research' for s in slides):
            warnings.append('No research slide. Add the questions for users whose answers would most change the plan.')
    without_why = [i for i, s in enumerate(slides, 1) if s['kind'] in INFO_KINDS and not s.get('why')]
    if without_why:
        warnings.append('Slides ' + ', '.join(map(str, without_why)) + ' do not say why it matters (add why).')
    warnings.extend(plain_language(data))
    data['seconds'] = total
    return data, warnings


def validate_usage(usage):
    """The cover's usage line: where the project stands against its goal, and which data says so."""
    if usage is None:
        raise ValueError('Deck needs usage, the result of the usage data step (references/usage-data.md). When nothing measures the project, set status to no-data and list where you looked in searched.')
    if not isinstance(usage, dict):
        raise ValueError('usage must be an object.')
    known(usage, 'usage_summary', 'Usage')
    if usage.get('status') not in USAGE_STATUS:
        raise ValueError(f'usage status must be one of {USAGE_STATUS}.')
    text(usage, 'goal', 'Usage', required=False)
    sources, searched = usage.get('sources', []), usage.get('searched', [])
    if not isinstance(sources, list):
        raise ValueError('usage sources must be a list.')
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError('usage sources must be objects.')
        known(source, 'source', 'Usage source')
        text(source, 'name', 'Usage source')
        text(source, 'as_of', 'Usage source', required=False)
        if source.get('url'):
            check_url(source['url'], 'Usage source')
    if not isinstance(searched, list) or not all(isinstance(x, str) and x.strip() for x in searched):
        raise ValueError('usage searched must be a list of nonempty strings.')
    status = usage['status']
    if status == 'no-data' and (sources or not searched):
        raise ValueError('usage status no-data means no sources, and searched must list where you looked.')
    if status == 'unreachable' and (sources or not searched):
        raise ValueError('usage status unreachable means the data exists but you could not read it: no sources, and searched must name each place and why it was out of reach.')
    if status not in NO_USAGE and not sources:
        raise ValueError(f'usage status {status} needs sources: name each data source and how fresh it is.')
    if status in GOAL_STATUS and not usage.get('goal'):
        raise ValueError(f'usage status {status} needs the goal in words.')
    if status == 'no-goal' and usage.get('goal'):
        raise ValueError('usage status no-goal means no goal is agreed yet; drop goal, or pick where you stand against it.')
    return usage


def validate_mission(mission):
    """The cover's mission block: what the project is for, the roadmap toward it, and how sure we are that it is right."""
    if not isinstance(mission, dict):
        raise ValueError('Deck needs mission: the statement, the roadmap and progress along it, and whether the director has confirmed it. When it is a guess, say so with clarity inferred or unclear.')
    known(mission, 'mission', 'Mission')
    text(mission, 'statement', 'Mission')
    text(mission, 'source', 'Mission', required=False)
    if mission.get('clarity') not in CLARITY:
        raise ValueError(f'mission clarity must be one of {CLARITY}.')
    if mission['clarity'] == 'confirmed' and not mission.get('source'):
        raise ValueError('A confirmed mission needs source: where the director said or approved it.')
    roadmap = mission.get('roadmap')
    if not isinstance(roadmap, list) or not 2 <= len(roadmap) <= 6:
        raise ValueError('mission roadmap needs 2 to 6 milestones.')
    for step in roadmap:
        if not isinstance(step, dict):
            raise ValueError('mission roadmap milestones must be objects.')
        known(step, 'milestone', 'Roadmap milestone')
        text(step, 'label', 'Roadmap milestone')
        text(step, 'when', 'Roadmap milestone', required=False)
        if step.get('state') not in ROADMAP_STATES:
            raise ValueError(f'Roadmap milestone state must be one of {ROADMAP_STATES}.')
    return mission


def plain_language(data):
    """Warn about insider shorthand on anything the director reads. Evidence and captions are exempt."""
    found = []
    mission = data.get('mission', {})
    fields = [('Cover', data.get('headline', '')), ('Cover', data.get('what_it_is', '')), ('Cover', data.get('usage', {}).get('goal', '')),
              ('Cover', mission.get('statement', ''))]
    fields += [('Cover', m['label']) for m in mission.get('roadmap', [])]
    for number, slide in enumerate(data['slides'], 1):
        label = f'Slide {number}'
        for field in ('title', 'lede', 'why', 'say', 'question', 'context', 'recommendation', 'default', 'data_from', 'cost'):
            fields.append((label, slide.get(field, '')))
        fields += [(label, a['question'] + ' ' + a['learn']) for a in slide.get('asks', [])]
        fields += [(label, p['text']) for p in slide.get('points', [])]
        fields += [(label, o['label'] + ' ' + o['consequence']) for o in slide.get('options', [])]
        fields += [(label, s) for s in slide.get('suggestions', [])]
    for label, value in fields:
        for pattern, kind in JARGON:
            match = pattern.search(value or '')
            if match:
                found.append(f'{label} has {kind} ("{match.group(0)}"). Say it plainly, or move it to evidence.')
                break
    return found


def claim_id(slide, label, ids):
    identifier = text(slide, 'id', label)
    if not re.fullmatch(r'[a-z][a-z0-9-]*', identifier) or identifier in ids:
        raise ValueError(f'{label} {slide["kind"]} id must be a unique lowercase identifier.')
    ids.add(identifier)


def validate_question(slide, label, ids, base):
    """An open question: something only the director knows, answered in words rather than by picking an option."""
    claim_id(slide, label, ids)
    for field in ('question', 'context', 'default'):
        text(slide, field, label)
    text(slide, 'needed_by', label, required=False)
    suggestions = slide.get('suggestions', [])
    if not isinstance(suggestions, list) or len(suggestions) > 4 or not all(isinstance(x, str) and x.strip() and len(x) <= 60 for x in suggestions):
        raise ValueError(f'{label} suggestions must be at most four short answers (60 characters each).')
    if slide.get('visual') is not None:
        validate_visual(slide['visual'], label, base)
    check_links(slide.get('evidence', []), label)


def validate_mock(slide, label, ids, base):
    """A feature or design change we have not built, shown as a picture so the director can react before anyone builds it."""
    claim_id(slide, label, ids)
    for field in ('title', 'lede', 'cost', 'default'):
        text(slide, field, label)
    text(slide, 'why', label, required=False)
    visual = slide.get('visual')
    if not isinstance(visual, dict) or visual.get('type') not in MOCK_VISUALS:
        raise ValueError(f'{label} mock needs a picture of the idea: a visual of type {MOCK_VISUALS}.')
    validate_visual(visual, label, base)
    check_links(slide.get('evidence', []), label)


def validate_research(slide, label, ids, base=None):
    """The questions for users whose answers would most change the plan. The director ticks the ones to send."""
    claim_id(slide, label, ids)
    for field in ('title', 'lede', 'default'):
        text(slide, field, label)
    asks = slide.get('asks')
    if not isinstance(asks, list) or not 2 <= len(asks) <= MAX_ASKS:
        raise ValueError(f'{label} research needs 2 to {MAX_ASKS} asks.')
    for ask in asks:
        if not isinstance(ask, dict):
            raise ValueError(f'{label} asks must be objects.')
        known(ask, 'ask', f'{label} ask')
        for field in ('who', 'question', 'learn', 'how'):
            text(ask, field, f'{label} ask')
    check_links(slide.get('evidence', []), label)


def validate_decision(slide, label, ids, base=None):
    claim_id(slide, label, ids)
    if slide.get('timing') not in TIMINGS:
        raise ValueError(f'{label} timing must be made or upcoming.')
    for field in ('question', 'context', 'recommendation', 'default'):
        text(slide, field, label)
    options = slide.get('options')
    if not isinstance(options, list) or not 2 <= len(options) <= 4:
        raise ValueError(f'{label} needs 2 to 4 options.')
    for option in options:
        if not isinstance(option, dict):
            raise ValueError(f'{label} options must be objects.')
        known(option, 'option', f'{label} option')
        text(option, 'label', f'{label} option')
        text(option, 'consequence', f'{label} option')
    for field in ('recommended', 'current'):
        value = slide.get(field)
        if field == 'current' and slide['timing'] == 'upcoming':
            if value is not None:
                raise ValueError(f'{label} is upcoming, so nothing is current yet.')
            continue
        if type(value) is not int or not 0 <= value < len(options):
            raise ValueError(f'{label} {field} must index one of its options.')
    if slide.get('reversibility') not in REVERSIBILITY:
        raise ValueError(f'{label} reversibility must be one of {REVERSIBILITY}.')
    for field in ('reversibility_note', 'needed_by'):
        text(slide, field, label, required=False)
    check_links(slide.get('evidence', []), label)


def say(slide):
    return f'<p class="say"><span>Voiceover</span>{esc(slide["say"])}</p>' if slide.get('say') else ''


def details(rows, slide):
    """The small print of a call (the default, how reversible it is, the sources), folded away so the slide shows only the choice."""
    evidence = slide.get('evidence', [])
    if evidence:
        rows = rows + [('Sources', None)]
    body = ''.join(f'<div><dt>{esc(k)}</dt><dd>{esc(v) if v is not None else ", ".join(link(e["label"], e.get("url")) for e in evidence)}</dd></div>' for k, v in rows)
    return f'<details class="more"><summary>Details</summary><dl class="terms">{body}</dl></details>'


def link(label, url):
    return f'<a href="{esc(url)}" target="_blank" rel="noopener">{esc(label)}</a>' if url else esc(label)


def render_visual(v):
    if v['type'] == 'image':
        body = f'<img src="{esc(v["src"])}" alt="{esc(v["alt"])}">'
    elif v['type'] == 'gallery':
        body = f'<div class="gallery" style="--n:{len(v["images"])}">' + ''.join(f'<figure><img src="{esc(i["src"])}" alt="{esc(i["alt"])}"><b>{esc(i["label"])}</b></figure>' for i in v['images']) + '</div>'
    elif v['type'] == 'slider':
        before, after = v['before'], v['after']
        body = f'''<div class="slider" style="--pos:50%"><img src="{esc(after['src'])}" alt="{esc(after['alt'])}"><div class="slider-before"><img src="{esc(before['src'])}" alt="{esc(before['alt'])}"></div><span class="slider-handle" aria-hidden="true"></span><b class="slider-label before">{esc(before['label'])}</b><b class="slider-label after">{esc(after['label'])}</b><input type="range" min="0" max="100" value="50" aria-label="Drag to compare {esc(before['label'])} with {esc(after['label'])}"></div>'''
    elif v['type'] == 'line':
        # The page script draws the chart from this data, so a hand-built deck needs no coordinate math.
        chart = {k: v[k] for k in ('question', 'unit', 'x', 'series') if k in v}
        body = f'<div class="chart line-chart" data-chart="{esc(json.dumps(chart, ensure_ascii=False))}"><p class="question">{esc(v["question"])}</p></div>'
    elif v['type'] == 'stats':
        arrow = {'good': '▲', 'bad': '▼', 'neutral': '●'}
        body = f'<div class="stats" style="--n:{len(v["stats"])}">' + ''.join(f'<div class="stat tone-{esc(st.get("tone", "neutral"))}"><b>{esc(st["value"])}</b><span>{esc(st["label"])}</span>' + (f'<em><i aria-hidden="true">{arrow[st.get("tone", "neutral")]}</i>{esc(st["change"])}</em>' if st.get('change') else '') + '</div>' for st in v['stats']) + '</div>'
    elif v['type'] == 'bars':
        top = max(b['value'] for b in v['bars'])
        unit = f' {esc(v["unit"])}' if v.get('unit') else ''
        rows = ''.join(f'<div class="row{" hi" if b.get("highlight") else ""}"><span>{esc(b["label"])}</span><span class="track2"><span class="fill" style="width:{b["value"] / top * 100:.1f}%"></span></span><b>{esc(format(b["value"], "g"))}{unit}</b></div>' for b in v['bars'])
        body = f'<div class="bars"><p class="question">{esc(v["question"])}</p>{rows}</div>'
    elif v['type'] == 'goal':
        body = render_goal(v)
    elif v['type'] == 'flow':
        body = '<ol class="flow">' + ''.join(f'<li class="state-{esc(s.get("state", "done"))}"><strong>{esc(s["label"])}</strong><span>{esc(s.get("detail", ""))}</span></li>' for s in v['steps']) + '</ol>'
    elif v['type'] == 'compare':
        body = '<div class="compare">' + ''.join(f'<div class="{side}"><b>{esc(v[side]["label"])}</b><p>{esc(v[side]["text"])}</p></div>' for side in ('before', 'after')) + '</div>'
    else:
        body = f'<pre><code>{esc(v["text"])}</code></pre>'
    caption = f'<figcaption>{esc(v["caption"])}</figcaption>' if v.get('caption') else ''
    return f'<figure class="figure figure-{v["type"]}">{body}{caption}</figure>'


def render_goal(v):
    """Progress from the baseline toward the target, with where the current trend lands. Static markup, so hand-built decks need no script."""
    base, unit = v.get('baseline', 0), v.get('unit', '')
    share = lambda x: max(0.0, min(1.0, (x - base) / (v['target'] - base))) * 100
    icon = {'on-track': '✓', 'at-risk': '!', 'off-track': '✕', 'too-early': '…'}[v['status']]
    by = f' by {esc(v["by"])}' if v.get('by') else ''
    now = f'{with_unit(v["current"], unit)} of {with_unit(v["target"], unit)}{by}'
    projected, marker = '', ''
    if 'projected' in v:
        projected = f'<span>At this pace: {esc(with_unit(v["projected"], unit))}{by}</span>'
        marker = f'<span class="goal-proj" style="left:{share(v["projected"]):.1f}%"></span>'
        now += f', heading for {with_unit(v["projected"], unit)}'
    return (f'<div class="goal goal-{v["status"]}"><div class="goal-head"><span>{esc(v["metric"])}</span><i>{icon} {STATUS_LABELS[v["status"]]}</i></div>'
            f'<p class="goal-now"><b>{esc(with_unit(v["current"], unit))}</b> of {esc(with_unit(v["target"], unit))}{by}</p>'
            f'<div class="goal-track" role="img" aria-label="{esc(v["metric"])}: {esc(now)}"><span class="goal-fill" style="width:{share(v["current"]):.1f}%"></span>{marker}</div>'
            f'<div class="goal-scale"><span>{esc(with_unit(base, unit))}</span>{projected}<span>Goal {esc(with_unit(v["target"], unit))}</span></div></div>')


def render_info(slide, number):
    eyebrow = {'visual': 'What it looks like', 'status': 'Where things stand', 'usage': 'What the usage data says'}[slide['kind']]
    if slide['kind'] == 'usage':
        eyebrow += f' · {slide["data_from"]}'
    extra = ''
    if slide['kind'] in ('status', 'usage') and slide.get('points'):
        default_state = 'up' if slide['kind'] == 'usage' else 'done'
        extra = '<ul class="points">' + ''.join(f'<li class="state-{esc(p.get("state", default_state))}"><i>{esc(p.get("state", default_state).replace("-", " "))}</i><span>{link(p["text"], p.get("url"))}</span></li>' for p in slide['points']) + '</ul>'
    figure = render_visual(slide['visual'])
    # A status picture sits beside its points so the slide fits without scrolling.
    extra = f'<div class="split">{extra}{figure}</div>' if extra else figure
    why = f'<p class="why"><b>Why it matters</b>{esc(slide["why"])}</p>' if slide.get('why') else ''
    evidence = slide.get('evidence', [])
    sources = '<details class="evidence"><summary>Sources</summary>' + ', '.join(link(e['label'], e.get('url')) for e in evidence) + '</details>' if evidence else ''
    return f'''<section class="slide info {slide['kind']}" data-kind="{slide['kind']}" data-label="{esc(eyebrow)}" data-seconds="{slide['seconds']}" aria-label="Slide {number}">
<h2>{esc(slide['title'])}</h2><p class="lede">{esc(slide['lede'])}</p>{extra}{why}{sources}{say(slide)}</section>'''


def render_decision(slide, number, index):
    made = slide['timing'] == 'made'
    eyebrow = f'Call {index} · {"Already made, reverse?" if made else "Coming up, your call"}'
    cards = []
    for i, option in enumerate(slide['options']):
        tags = ''
        if made and i == slide['current']:
            tags += '<span class="tag current">In effect now</span>'
        if i == slide['recommended']:
            tags += '<span class="tag rec">My rec</span>'
        cards.append(f'''<button type="button" class="option" data-decision="{esc(slide['id'])}" data-option="{i}" aria-pressed="false"><span class="option-head"><b>{chr(65 + i)}</b>{tags}</span><strong>{esc(option['label'])}</strong><span>{esc(option['consequence'])}</span></button>''')
    current = f' data-current="{slide["current"]}"' if made else ''
    rev = {'cheap': 'Cheap to change later', 'costly': 'Gets costly to change', 'one-way': 'One-way door'}[slide['reversibility']]
    facts = f'<span class="fact rev-{slide["reversibility"]}">{rev}</span>' + (f'<span class="fact">Need it by: {esc(slide["needed_by"])}</span>' if slide.get('needed_by') else '')
    more = [("If you don't weigh in", slide['default'])] + ([(rev, slide['reversibility_note'])] if slide.get('reversibility_note') else [])
    return f'''<section class="slide decision {slide['timing']}" data-kind="decision" data-label="{esc(eyebrow)}" data-id="{esc(slide['id'])}" data-timing="{slide['timing']}" data-recommended="{slide['recommended']}"{current} data-default="{esc(slide['default'])}" data-seconds="{slide['seconds']}" aria-label="Slide {number}">
<h2>{esc(slide['question'])}</h2><p class="lede">{esc(slide['context'])}</p>
<div class="options" style="--count:{len(slide['options'])}">{''.join(cards)}</div>
<p class="pick-why"><b>Why I'd pick {chr(65 + slide['recommended'])}</b>{esc(slide['recommendation'])}</p><p class="facts">{facts}</p>
<label class="note-field">Your note <textarea data-note="{esc(slide['id'])}" rows="1" placeholder="Optional. Context, a constraint, or a different option."></textarea></label>{details(more, slide)}{say(slide)}</section>'''


def render_question(slide, number, index):
    chips = ''
    if slide.get('suggestions'):
        chips = '<div class="chips" role="group" aria-label="Quick answers">' + ''.join(f'<button type="button" class="chip" data-question="{esc(slide["id"])}" data-option="{i}" aria-pressed="false">{esc(x)}</button>' for i, x in enumerate(slide['suggestions'])) + '</div>'
    figure = render_visual(slide['visual']) if slide.get('visual') else ''
    facts = f'<p class="facts"><span class="fact">Need it by: {esc(slide["needed_by"])}</span></p>' if slide.get('needed_by') else ''
    more = details([("If you don't answer", slide['default'])], slide)
    return f'''<section class="slide question" data-kind="question" data-label="Question {index} · Only you know this" data-id="{esc(slide['id'])}" data-default="{esc(slide['default'])}" data-seconds="{slide['seconds']}" aria-label="Slide {number}">
<h2>{esc(slide['question'])}</h2><p class="lede">{esc(slide['context'])}</p>{f'<div class="ask-split">{figure}<div>' if figure else ''}{chips}
<label class="note-field answer">Your answer <textarea data-note="{esc(slide['id'])}" rows="2" placeholder="A sentence is plenty."></textarea></label>{facts}{'</div></div>' if figure else ''}{more}{say(slide)}</section>'''


def render_mock(slide, number, index):
    figure = render_visual(slide['visual']).replace('class="figure', 'class="mocked figure', 1)
    chips = '<div class="chips" role="group" aria-label="Your reaction">' + ''.join(f'<button type="button" class="chip" data-question="{esc(slide['id'])}" data-option="{i}" aria-pressed="false">{esc(x)}</button>' for i, x in enumerate(REACTIONS)) + '</div>'
    why = f'<p class="why"><b>Why this one</b>{esc(slide["why"])}</p>' if slide.get('why') else ''
    more = details([("If you don't react", slide['default'])], slide)
    return f'''<section class="slide mock" data-kind="mock" data-label="Mock {index} · Not built yet, your reaction" data-id="{esc(slide['id'])}" data-default="{esc(slide['default'])}" data-seconds="{slide['seconds']}" aria-label="Slide {number}">
<h2>{esc(slide['title'])}</h2><p class="lede">{esc(slide['lede'])}</p>
<div class="ask-split">{figure}<div>{why}{chips}
<label class="note-field answer">What would you change? <textarea data-note="{esc(slide['id'])}" rows="2" placeholder="Optional. What's missing, what's wrong, who it's for."></textarea></label>
<p class="facts"><span class="fact">Cost: {esc(slide['cost'])}</span></p></div></div>{more}{say(slide)}</section>'''


def render_research(slide, number):
    items = ''.join(f'''<button type="button" class="ask-item" data-research="{esc(slide['id'])}" data-option="{i}" aria-pressed="false"><span class="who">{esc(a['who'])}</span><strong>{esc(a['question'])}</strong><span><b>What it would change</b> {esc(a['learn'])}</span><span><b>How we'd ask</b> {esc(a['how'])}</span></button>''' for i, a in enumerate(slide['asks']))
    more = details([("If you don't pick", slide['default'])], slide)
    return f'''<section class="slide research" data-kind="research" data-label="Questions for users · Tick the ones to send" data-id="{esc(slide['id'])}" data-default="{esc(slide['default'])}" data-seconds="{slide['seconds']}" aria-label="Slide {number}">
<h2>{esc(slide['title'])}</h2><p class="lede">{esc(slide['lede'])}</p>
<div class="asks" style="--count:{len(slide['asks'])}">{items}</div>
<label class="note-field">Your note <textarea data-note="{esc(slide['id'])}" rows="1" placeholder="Optional. A better question, or someone else to ask."></textarea></label>
{more}{say(slide)}</section>'''


def render_mission(mission):
    steps = ''.join(f'<li class="road-{m["state"]}"><i>{esc(m["state"])}</i><span>{esc(m["label"])}</span>' + (f'<em>{esc(m["when"])}</em>' if m.get('when') else '') + '</li>' for m in mission['roadmap'])
    return (f'<div class="mission mission-{mission["clarity"]}"><p class="mission-statement"><b>Mission</b>{esc(mission["statement"])}<i>{CLARITY_LABELS[mission["clarity"]]}</i></p>'
            f'<ol class="roadmap" aria-label="Roadmap">{steps}</ol></div>')


def render_usage(usage):
    status = usage['status']
    goal = f'<span>Goal: {esc(usage["goal"])}</span>' if usage.get('goal') else '<span>No agreed goal yet</span>' if status == 'no-goal' else ''
    if status == 'no-data':
        found = '<span class="src">Nothing measures this yet. Looked in: ' + esc('; '.join(usage['searched'])) + '</span>'
    elif status == 'unreachable':
        found = '<span class="src">The data exists, but I could not read it: ' + esc('; '.join(usage['searched'])) + '</span>'
    else:
        found = '<span class="src">Data: ' + ', '.join(link(s['name'], s.get('url')) + (f' (through {esc(s["as_of"])})' if s.get('as_of') else '') for s in usage['sources']) + '</span>'
    return f'<p class="usage-line usage-line-{status}"><i>{STATUS_LABELS[status]}</i>{goal}{found}</p>'


def render_slides(data):
    decisions = [s for s in data['slides'] if s['kind'] == 'decision']
    questions = [s for s in data['slides'] if s['kind'] == 'question']
    metrics = ''.join(f'<div class="metric"><b>{esc(m["value"])}</b><span>{esc(m["label"])}</span></div>' for m in data.get('metrics', []))
    gaps = f'<p class="gaps">Not checked: {esc("; ".join(data["gaps"]))}</p>' if data.get('gaps') else ''
    calls = sum(s['kind'] in CALL_KINDS for s in data['slides'])
    mocks = [s for s in data['slides'] if s['kind'] == 'mock']
    research = [s for s in data['slides'] if s['kind'] == 'research']
    made = sum(s['timing'] == 'made' for s in decisions)
    count = f'{calls} thing{"s" if calls != 1 else ""} need{"" if calls != 1 else "s"} you' + (f', {made} of them about reversing something already in place' if made else '')
    what = f'<p class="what">{esc(data["what_it_is"])}</p>' if data.get('what_it_is') else ''
    hero = render_visual(data['hero']).replace('class="figure', 'class="hero figure', 1) if data.get('hero') else ''
    usage = render_usage(data['usage']) if data.get('usage') else ''
    mission = render_mission(data['mission']) if data.get('mission') else ''
    parts = [f'''<section class="slide cover{' has-hero' if hero else ''}" data-kind="cover" data-label="Check-in" data-seconds="{SECONDS['cover']}" aria-label="Slide 1">
<div class="eyebrow">Check-in · {esc(data['project'])} · {esc(data['window'])}</div>{what}{mission}<h1>{esc(data['headline'])}</h1>{hero}
<div class="metrics">{metrics}</div>{usage}<p class="count">{count}. About {round(data['seconds'] / 60)} minutes.</p></section>''']
    number, call, asked, mocked = 1, 0, 0, 0
    for slide in data['slides']:
        number += 1
        if slide['kind'] == 'decision':
            call += 1
            parts.append(render_decision(slide, number, call))
        elif slide['kind'] == 'question':
            asked += 1
            parts.append(render_question(slide, number, asked))
        elif slide['kind'] == 'mock':
            mocked += 1
            parts.append(render_mock(slide, number, mocked))
        elif slide['kind'] == 'research':
            parts.append(render_research(slide, number))
        else:
            parts.append(render_info(slide, number))
    nexts = ''.join(f'<li>{esc(x)}</li>' for x in data['next'])
    parts.append(f'''<section class="slide close" data-kind="close" data-label="Wrap-up" data-seconds="{SECONDS['close']}" aria-label="Slide {number + 1}">
<h2>Your calls</h2><div class="wrap"><ol class="recap" id="recap"></ol><div>
<label class="note-field">Anything else <textarea data-note="_general" rows="2" placeholder="Optional. Priorities, worries, or a question for me."></textarea></label>
<div class="actions"><button type="button" id="copy">Copy my calls</button><span id="copied" role="status"></span></div>
<div class="cooking"><b>While you decide, I keep going on</b><ul>{nexts}</ul>{gaps}</div></div></div></section>''')
    return '\n'.join(parts)


def page(data):
    assets = Path(__file__).resolve().parent.parent / 'assets'
    template = (assets / 'deck.html').read_text(encoding='utf-8')
    # The page script reads each call from the slide markup itself; meta only names the deck.
    meta = {'deck': data['deck_id'], 'project': data['project'], 'date': data['created_at'][:10]}
    replacements = {
        'TITLE': esc(data['project']),
        'SLIDES': render_slides(data),
        'CSS': (assets / 'components' / 'deck.css').read_text(encoding='utf-8'),
        'JS': (assets / 'components' / 'deck.js').read_text(encoding='utf-8'),
        'META': json.dumps(meta, ensure_ascii=False).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026'),
    }
    # One pass, so template-like text inside the deck stays literal.
    return re.sub(r'@@([A-Z]+)@@', lambda m: replacements[m.group(1)], template)


STARTER_NOTE = '''<!--
Starter deck for building a check-in by hand, when the renderer can't run (no Python, or a chat without tools).
Generated from assets/sample/deck.json by render_deck.py --starter; never edit this file directly.

Copy this whole file and keep the <style> and the page <script> exactly as they are: they are the look.
Then rewrite the slides inside the main element. Each slide is marked with a COMPONENT comment.
Delete the ones you don't need, duplicate the ones you do, and change only the words, numbers and images.

- Escape <, > and & in your text. Put pictures in as data: URIs or https links.
- Decision slides: data-id must be unique, data-recommended and data-current are option positions from 0,
  data-default is what you do with no answer. Question, mock and research slides need data-id and data-default.
- Cover mission: keep it on every deck. Use the mission-confirmed, mission-inferred or mission-unclear class with
  its label, and give each roadmap step a road-done, road-now, road-next or road-later class. When the mission is
  not confirmed, the first call is a question slide with data-id mission.
- Each slide's data-label is the short line the top bar shows for it ("Call 1 · Coming up, your call"); keep the
  wording of the one you copied. Slides have no heading above the title.
- Fewer words: a title of ten words, a lede of one sentence, three points at most, and a picture on every
  information slide. The page shrinks a slide that still overflows, but cut words before relying on that.
- Mock slides keep the three reaction chips (Build it, Change it, Not now) as they are.
- Bars: each fill width is the value divided by the largest value, as a percent.
- Goal tracker: the fill width is (current - baseline) / (target - baseline) as a percent, and the dashed
  marker's left is the same for the projected value. Keep the status class and its label in step.
- Cover usage line: keep it on every deck. With no data, use the usage-line-no-data class and list where you looked.
- Line charts: edit only the JSON in data-chart (question, unit, x labels, series with one value per label).
- Set the deck name and date in the meta script near the bottom, and the project name in <title> and the header.
- Keep the rules in references/deck-data.md: a call within the first three slides, no more than two
  information slides in a row, at most two mocks, about six minutes in total.
-->'''


def starter():
    """The sample deck, rendered with fixed ids and a COMPONENT comment before each slide, for hand-building."""
    sample = Path(__file__).resolve().parent.parent / 'assets' / 'sample' / 'deck.json'
    data, _ = validate(json.loads(sample.read_text(encoding='utf-8')), sample.parent)
    data.update(deck_id='starter', created_at='2026-01-01T00:00:00')
    names = ['cover slide (what it is, mission and roadmap, headline, metrics, usage line)']
    for slide in data['slides']:
        visual = slide.get('visual', {}).get('type')
        names.append(f'{slide["kind"]} slide' + (f' with a {visual} visual' if visual else '') + (f' ({slide["timing"]})' if slide['kind'] == 'decision' else ''))
    names.append('closing recap (leave as is, except the "keep going on" list)')
    pieces = page(data).replace('<body>', '<body>\n' + STARTER_NOTE, 1).split('<section class="slide ')
    html_out = pieces[0] + ''.join(f'<!-- COMPONENT: {name} -->\n<section class="slide {rest}' for name, rest in zip(names, pieces[1:]))
    # The visuals the sample deck doesn't use, kept in an inert <template> so they never show as slides.
    extras = [
        dict(type='gallery', images=[dict(src='search-before.svg', alt='Old results', label='Before'), dict(src='search-after.svg', alt='New results', label='After')], caption='Two or three images side by side.'),
        dict(type='image', src='search-after.svg', alt='The new results page', caption='One screenshot or diagram.'),
        dict(type='bars', question='Searches per day still hitting the old system', bars=[dict(label='Warehouse scanner', value=1200, highlight=True), dict(label='Returns desk', value=300, highlight=True), dict(label='Staff search page', value=0)]),
        dict(type='flow', steps=[dict(label='Typed query', detail='Staff search page'), dict(label='Ranking', detail='Best match first', state='done'), dict(label='Filters', detail='Size and color', state='moving')]),
        dict(type='compare', before=dict(label='Before', text='Newest products first.'), after=dict(label='After', text='Best match first, typos forgiven.')),
        dict(type='code', text='$ search "blu ceramc mug"\n1. Blue ceramic mug, 12 oz'),
        dict(type='line', question='Seconds for staff to find a product, by week', unit='s', x=['Sep 22', 'Sep 29', 'Oct 6', 'Oct 13'], series=[dict(label='New search', values=[38, 21, 12, 8]), dict(label='Old page', values=[40, 41, 39, 40])]),
    ]
    more = []
    for visual in extras:
        validate_visual(visual, 'Starter', sample.parent)
        slide = dict(kind='visual', title=f'The {visual["type"]} component', lede='The lede says what changed for the user.', why='One sentence on why it matters.', visual=visual, seconds=SECONDS['visual'])
        more.append(f'<!-- COMPONENT: visual slide with a {visual["type"]} visual -->\n' + render_info(slide, 0))
    template = '<!-- More components. Copy a section out of this template into the deck to use it. -->\n<template id="more-components">\n' + '\n'.join(more) + '\n</template>\n</main>'
    head, tail = html_out.rsplit('</main>', 1)
    return head + template + tail


def latest(root, project_id):
    decks = []
    for file in (root / project_id).glob('*/deck.json'):
        try:
            decks.append((json.loads(file.read_text(encoding='utf-8'))['created_at'], file))
        except (ValueError, KeyError, OSError):
            continue
    # Folder names only resolve to the second, so order by the full timestamp.
    return max(decks)[1] if decks else None


def fit_check(deck):
    """Open the rendered deck in a headless browser and report slides that overflow. Returns (lines, note): the checker's
    findings, or a note saying the check could not run, so a skipped check is never mistaken for a pass."""
    checker = Path(__file__).with_name('check_fit.js')
    if not shutil.which('node'):
        return None, 'Fit not checked: Node is not installed. Look at every slide yourself; nothing may scroll.'
    try:
        if subprocess.run(['node', '-e', "require('playwright')"], capture_output=True, timeout=30).returncode != 0:
            return None, 'Fit not checked: Playwright is not installed for Node. Look at every slide yourself; nothing may scroll.'
        run = subprocess.run(['node', str(checker), str(deck)], capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, f'Fit not checked: the browser check did not finish ({type(error).__name__}).'
    lines = [line for line in run.stdout.splitlines() if line.strip()]
    if run.returncode not in (0, 1) or not lines:
        return None, 'Fit not checked: the browser check failed to start. ' + run.stderr.strip()[:200]
    return lines, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--deck', type=Path, help='Deck JSON to validate and render.')
    parser.add_argument('--archive', type=Path, default=Path.home() / 'Documents' / 'Project Check-ins')
    parser.add_argument('--latest', metavar='PROJECT_ID', help='Print the most recent archived deck.json for a project, then exit.')
    parser.add_argument('--check', action='store_true', help='Validate only; write nothing.')
    parser.add_argument('--starter', action='store_true', help='Rewrite assets/starter.html from the sample deck, then exit.')
    parser.add_argument('--no-fit', action='store_true', help='Skip the headless-browser check that every slide fits without scrolling.')
    args = parser.parse_args()
    if args.starter:
        (Path(__file__).resolve().parent.parent / 'assets' / 'starter.html').write_text(starter(), encoding='utf-8')
        return
    root = args.archive.expanduser().resolve()
    if args.latest:
        found = latest(root, args.latest)
        print(found or '')
        return
    if not args.deck:
        parser.error('--deck is required unless --latest is used.')
    try:
        data, warnings = validate(json.loads(args.deck.read_text(encoding='utf-8')), args.deck.resolve().parent)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    for warning in warnings:
        print('warning: ' + warning, file=sys.stderr)
    if args.check:
        print(json.dumps({'ok': True, 'seconds': data['seconds'], 'warnings': warnings}, indent=2))
        return
    if any((p / '.git').exists() for p in [root, *root.parents]):
        parser.error('Keep check-in archives outside Git repositories so they are not committed by accident.')
    now = datetime.now().astimezone()
    data.update(schema_version=1, deck_id=now.strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8], created_at=now.isoformat(), skill_version=VERSION)
    rendered = page(data)
    project_root = root / data['project_id']
    project_root.mkdir(parents=True, exist_ok=True)
    target = project_root / data['deck_id']
    staging = Path(tempfile.mkdtemp(prefix='.pending-', dir=project_root))
    try:
        (staging / 'deck.json').write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        (staging / 'deck.html').write_text(rendered, encoding='utf-8')
        staging.rename(target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    deck = target / 'deck.html'
    fit = None
    if not args.no_fit:
        fit, note = fit_check(deck)
        # A small window is allowed to shrink a slide; at laptop size and up an overflow means too much on the slide.
        for line in [note] if note else [line for line in fit if 'overflow' in line and not line.startswith('1024x')]:
            warnings.append(line)
            print('warning: ' + line, file=sys.stderr)
    print(json.dumps({'deck': str(deck), 'open': deck.as_uri(), 'data': str(target / 'deck.json'), 'seconds': data['seconds'], 'fit': fit, 'warnings': warnings}, indent=2))
    # Hosts without an artifact or page viewer just hand Greg this line.
    print(f'Open the deck in a browser: {deck.as_uri()}', file=sys.stderr)


if __name__ == '__main__':
    main()
