import { OpenSheetMusicDisplay } from 'opensheetmusicdisplay';
import {
  binderSides, singleSides, EDGE_IN, FOLIO_IN, HOLE_IN, SINGLE_ASPECT, SINGLE_MARGIN_IN, gapForFill, pageStartsFromIndexes,
} from '../../../shared/binderPrint';
import { orderChordFingers } from './chordFingers';
import { drawRangeByPosition } from './drawRange';
import { forOsmd } from '../../engine/osmdXml';

interface FingeringEntry {
  FingeringEntries?: { SVGNode?: unknown }[];
}

const hintColourPattern = /#(?:7c3aed|22c55e|16a34a|ef4444|dc2626|3b82f6|2563eb)/gi;

/** Detect the app's hint colours in printed output. */
export function hasHintColour(html: string): boolean {
  return new RegExp(hintColourPattern.source, 'i').test(html);
}

function escapeHtml(value: string): string {
  return value.replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** Fingerings navy bold sans-serif, so they never read as the (plain serif black) bar numbers, even on a grey print (#6107). */
function inkFingerings(osmd: OpenSheetMusicDisplay) {
  for (const staves of osmd.GraphicSheet.MeasureList) {
    for (const measure of staves) {
      for (const entry of measure?.staffEntries ?? []) {
        for (const label of (entry as unknown as FingeringEntry).FingeringEntries ?? []) {
          const node = label.SVGNode;
          if (!(node instanceof SVGElement)) continue;
          for (const element of [node, ...node.querySelectorAll('*')]) {
            if (!(element instanceof SVGElement)) continue;
            element.style.fill = FINGER_INK;
            element.style.fontWeight = 'bold';
            element.style.fontFamily = 'Arial, Helvetica, sans-serif';
          }
        }
      }
    }
  }
}

/**
 * #7426 (JP, 12/4 lesson): a character word like "Giocoso" or "dolce" prints in the same bold upright
 * type as a tempo word like "Lento", so they read as the same kind of marking. OSMD sets tempo words
 * bold and mood/other words italic; marks that change over time (rit., accel., cresc.) stay italic.
 */
const GRADUAL = /^(rit|ritard|riten|rall|accel|stringendo|allarg|smorz|morendo|cresc|decresc|dim|poco a poco|a tempo)/i;
function oneWordStyle(root: HTMLElement) {
  // OSMD draws mood and other words italic, tempo words bold upright, dynamics (p, mf) bold italic.
  for (const text of root.querySelectorAll('svg text')) {
    const word = (text.textContent ?? '').trim();
    if (text.getAttribute('font-style') !== 'italic' || text.getAttribute('font-weight') === 'bold') continue;
    if (!/^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ .'-]{2,}$/.test(word) || GRADUAL.test(word)) continue;
    text.setAttribute('font-style', 'normal');
    text.setAttribute('font-weight', 'bold');
  }
}

/**
 * #7426 (JP, 12/4 lesson): a bar number on the LAST bar of each line too, not only the first (#6107).
 * OSMD can only number every bar or each line's first, so the end number is a copy of the line's start
 * number (same font, size and ink), right-aligned to the line's last barline and set above whatever is
 * drawn over that bar, so it never sits on a barline or a time signature.
 */
function numberLineEnds(osmd: OpenSheetMusicDisplay) {
  const unit = 10 * (osmd.zoom || 1); // OSMD units to SVG px
  // OSMD's label node is its <text>, or a group holding it.
  const textOf = (drawn: unknown) =>
    drawn instanceof SVGTextElement ? drawn : drawn instanceof SVGElement ? drawn.querySelector('text') : null;
  for (const page of osmd.GraphicSheet?.MusicPages ?? []) {
    // A start number OSMD drew on this page: the look (font, size, ink) and the units-to-px offset.
    // The first line has none (OSMD never numbers bar 1), so it borrows another line's.
    let model: { node: SVGTextElement; dx: number; dy: number; lift: number } | null = null;
    for (const system of page.MusicSystems ?? []) {
      const start = system.MeasureNumberLabels?.[0];
      const node = textOf(start?.SVGNode);
      const line = system.StaffLines?.[0];
      if (!start || !node || !line) continue;
      const at = start.PositionAndShape.AbsolutePosition;
      const dx = parseFloat(node.getAttribute('x') ?? '') - at.x * unit;
      const dy = parseFloat(node.getAttribute('y') ?? '') - at.y * unit;
      if (!Number.isFinite(dx) || !Number.isFinite(dy)) continue;
      // The start number's bottom sits this far above the staff (or its ink); the end one matches.
      model = { node, dx, dy, lift: Math.max(0.3, line.PositionAndShape.AbsolutePosition.y - at.y) };
      break;
    }
    if (!model) continue;
    const { dx, dy } = model;
    for (const system of page.MusicSystems ?? []) {
      const line = system.StaffLines?.[0];
      if (!line) continue;
      const startText = system.MeasureNumberLabels?.[0]?.Label.text;
      const measures = line.Measures.filter((m) => m.MeasureNumber > 0 && m.parentSourceMeasure);
      const last = measures[measures.length - 1];
      if (!last || measures.length < 2) continue; // a one-bar line already has its number
      const text = String(last.parentSourceMeasure.getPrintedMeasureNumber());
      if (text === startText) continue;
      const node = textOf(system.MeasureNumberLabels?.[0]?.SVGNode) ?? model.node;
      const box = last.PositionAndShape;
      const left = box.RelativePosition.x;
      const right = left + box.BorderRight;
      // Only the ink right under the number counts (its own width at the barline): an 8va bracket or a
      // slur that ends earlier in the bar must not push it up into the line above or the credits.
      const width = text.length * 1.1 + 0.4; // OSMD units, at the bar-number size
      const sky = Math.min(0, line.SkyBottomLineCalculator.getSkyLineMinInRange(Math.max(left, right - width), right));
      const lineTop = line.PositionAndShape.AbsolutePosition.y;
      const endX = line.PositionAndShape.AbsolutePosition.x + right;
      const y = Math.min(lineTop + sky - 0.3, lineTop - model.lift);
      const copy = node.cloneNode(true) as SVGTextElement;
      copy.textContent = text;
      copy.setAttribute('text-anchor', 'end');
      copy.setAttribute('x', String(endX * unit + dx - 1));
      copy.setAttribute('y', String(y * unit + dy));
      copy.setAttribute('data-line-end-number', text);
      node.parentNode?.insertBefore(copy, node.nextSibling);
    }
  }
}

/** Navy, not one of the app's hint colours (those are blanked in print). */
const FINGER_INK = '#1e3a8a';

// Draw widths (px): wide keeps his paper's line breaks; no narrower than this or bars get crowded.
const WIDE_PX = 1400;
const NARROW_PX = 760;

/** OSMD's own Letter paging: the first bar (counted by position, as the layouts do) of each page. */
async function osmdPageStarts(div: HTMLDivElement, musicxml: string): Promise<number[]> {
  div.replaceChildren();
  div.style.width = WIDE_PX + 'px';
  const osmd = new OpenSheetMusicDisplay(div, {
    autoResize: false,
    backend: 'svg',
    autoBeam: true,
    pageFormat: 'Letter_P',
    newSystemFromXML: true,
    drawMeasureNumbers: true,
    drawMeasureNumbersOnlyAtSystemStart: true,
    drawPartNames: false,
    drawFingerings: true,
    cursorsOptions: [],
  });
  await osmd.load(forOsmd(musicxml));
  osmd.render();
  const firsts = (osmd.GraphicSheet?.MusicPages ?? []).map(
    (page) => page.MusicSystems?.[0]?.GraphicalMeasures?.[0]?.[0]?.parentSourceMeasure?.measureListIndex);
  div.replaceChildren();
  return pageStartsFromIndexes(firsts);
}

/**
 * Render score pages as a complete Letter print document. 'both' (default, the binder): each page on
 * both sides of its sheet, punched edge padded. 'single' (#6584, the teacher PDF): each page once with
 * ordinary margins. Bar numbers are at the start of each line either way (#6107).
 */
export async function renderBinderHtml(opts: {
  musicxml: string;
  title: string;
  pageStarts: number[];
  sides?: 'both' | 'single';
}): Promise<{ html: string; pages: number }> {
  const { musicxml, title, pageStarts } = opts;
  const single = opts.sides === 'single';
  const div = document.createElement('div');
  // Wide, so OSMD keeps his paper's lines (the XML's system breaks) instead of wrapping; the
  // page is scaled down to the sheet afterwards.
  div.style.cssText = 'position:fixed;left:-20000px;top:0;width:' + WIDE_PX + 'px;background:#fff';
  try {
    document.body.appendChild(div);
    // With his paper's page starts, each paper page is drawn on its own (just its bars) and
    // scaled to fit one sheet, so the print pages match his paper. Without, OSMD pages it.
    // No usable scan layout (#6121): take OSMD's own Letter paging as the page starts, so those pieces
    // go through the same range draw and sheet fill. They follow OSMD's pages, not his paper's lines.
    const synthetic = pageStarts.length === 0;
    const starts = synthetic ? await osmdPageStarts(div, musicxml) : pageStarts;
    const ranges = starts.length
      ? starts.map((first, k) => [first, k + 1 < starts.length ? starts[k + 1] - 1 : Number.MAX_SAFE_INTEGER])
      : [null];
    const svgs: SVGSVGElement[] = [];
    for (const [k, range] of ranges.entries()) {
      const first = k === 0;
      const draw = async (width: number, gap?: number) => {
        div.replaceChildren();
        div.style.width = width + 'px';
        const osmd = new OpenSheetMusicDisplay(div, {
          autoResize: false,
          backend: 'svg',
          autoBeam: true,
          drawTitle: first,
          drawSubtitle: first,
          drawComposer: first,
          drawLyricist: first,
          drawCredits: first,
          pageFormat: range ? 'Endless' : 'Letter_P',
          pageBackgroundColor: '#FFFFFF',
          newSystemFromXML: true,
          // Bar numbers only at the start of each line (#6107), like his paper; fingering has its own ink.
          drawMeasureNumbers: true,
          drawMeasureNumbersOnlyAtSystemStart: true,
          drawPartNames: false,
          defaultColorMusic: '#000000',
          coloringEnabled: false,
          drawFingerings: true,
          cursorsOptions: [],
          // A page's last line runs full width like his paper's; the piece's very last line doesn't.
          stretchLastSystemLine: k < ranges.length - 1,
          ...(range ? { drawFromMeasureNumber: range[0], drawUpToMeasureNumber: range[1] } : {}),
        });
        await osmd.load(forOsmd(musicxml));
        orderChordFingers(osmd);
        drawRangeByPosition(osmd);
        if (gap !== undefined) osmd.EngravingRules.MinimumDistanceBetweenSystems = gap;
        osmd.render();
        return osmd;
      };
      const systemsOf = (osmd: OpenSheetMusicDisplay) => osmd.GraphicSheet?.MusicPages?.[0]?.MusicSystems?.length ?? 0;
      const sizeOf = () => {
        const svg = div.querySelector('svg');
        return { w: parseFloat(svg?.getAttribute('width') ?? ''), h: parseFloat(svg?.getAttribute('height') ?? '') };
      };
      let osmd = await draw(WIDE_PX);
      if (range) {
        // Bigger notes (#6090): draw as narrow as the line breaks allow (same number of lines as the wide
        // draw, which follows his paper's breaks); the notes then print larger on the sheet.
        const lines = systemsOf(osmd);
        let lo = NARROW_PX;
        let hi = WIDE_PX;
        for (let i = 0; i < 5 && hi - lo > 20; i++) {
          const mid = Math.round((lo + hi) / 2);
          if (systemsOf(await draw(mid)) === lines) hi = mid; else lo = mid;
        }
        osmd = await draw(hi);
        // Whatever height is still spare goes between the lines, re-drawn until the shape fits the sheet.
        let gap = osmd.EngravingRules.MinimumDistanceBetweenSystems;
        // A short last page of an OSMD-paged piece must not have its few lines blown apart.
        const cap = synthetic && systemsOf(osmd) < 3 ? gap * 2 : Number.POSITIVE_INFINITY;
        for (let pass = 0; pass < 3; pass++) {
          const { w, h } = sizeOf();
          const next = Math.min(gapForFill(w, h, systemsOf(osmd), gap, single ? SINGLE_ASPECT : undefined), cap);
          if (Math.abs(next - gap) < 0.25) break;
          gap = next;
          osmd.EngravingRules.MinimumDistanceBetweenSystems = gap;
          osmd.render();
        }
      }
      inkFingerings(osmd);
      oneWordStyle(div);
      numberLineEnds(osmd);
      svgs.push(...Array.from(div.querySelectorAll('svg')).map((svg) => svg.cloneNode(true) as SVGSVGElement));
    }
    const pages = svgs.length;
    const serializer = new XMLSerializer();
    const pageHtml = svgs.map((svg) => {
      const clone = svg;
      if (!clone.hasAttribute('viewBox')) {
        const width = parseFloat(svg.getAttribute('width') ?? '');
        const height = parseFloat(svg.getAttribute('height') ?? '');
        if (!Number.isFinite(width) || !Number.isFinite(height) || width <= 0 || height <= 0) {
          throw new Error('Rendered score page is missing valid SVG dimensions.');
        }
        clone.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
      }
      clone.setAttribute('width', '100%');
      clone.setAttribute('height', '100%');
      clone.setAttribute('preserveAspectRatio', 'xMidYMin meet');
      return serializer.serializeToString(clone);
    });
    const sides = (single ? singleSides(pages) : binderSides(pages)).map((page, i) =>
      '<div class="side' + (!single && i % 2 ? ' back' : '') + '" data-page="' + page + '">' + pageHtml[page - 1] +
      '<div class="folio">' + page + ' / ' + pages + '</div></div>',
    ).join('');
    const sideCss = single
      // Teacher PDF: even margin all round, folio centred in the bottom margin.
      ? '.side{width:8.5in;height:11in;box-sizing:border-box;padding:' + SINGLE_MARGIN_IN + 'in;page-break-after:always;break-after:page;overflow:hidden;position:relative}'
      : '.side{width:8.5in;height:11in;box-sizing:border-box;padding:' + EDGE_IN + 'in ' + EDGE_IN + 'in ' + FOLIO_IN + 'in ' + HOLE_IN + 'in;page-break-after:always;break-after:page;overflow:hidden;position:relative}' +
        // The back of each sheet is the same page turned over: the punched edge is now on the right.
        '.side.back{padding:' + EDGE_IN + 'in ' + HOLE_IN + 'in ' + FOLIO_IN + 'in ' + EDGE_IN + 'in}';
    const folioCss = single
      ? '.folio{position:absolute;bottom:0.15in;left:0;right:0;text-align:center;font:10pt sans-serif;color:#000}'
      : '.folio{position:absolute;bottom:0.15in;right:' + EDGE_IN + 'in;font:10pt sans-serif;color:#000}' +
        '.back .folio{right:auto;left:' + EDGE_IN + 'in}';
    const html = '<!DOCTYPE html><html><head><meta charset="utf-8"><title>' +
      escapeHtml(title) + '</title><style>' +
      '@page { size: letter; margin: 0 } html,body{margin:0;padding:0;background:#fff}' +
      sideCss +
      '.side:last-child{page-break-after:auto;break-after:auto}' +
      '.side svg{display:block;width:100%;height:100%}' +
      folioCss +
      '</style></head><body>' + sides + '</body></html>';
    return { html: html.replace(hintColourPattern, '#000000'), pages };
  } finally {
    div.remove();
  }
}
