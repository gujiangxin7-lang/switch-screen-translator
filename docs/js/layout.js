/**
 * Smart collision-aware placement engine (1:1 browser port of core/layout.py).
 * Positions Simplified Chinese translation badges directly below or beside foreign text
 * while avoiding covering neighboring source text or overlapping other badges.
 */

function charWidthUnits(ch) {
  const code = ch.charCodeAt(0);
  if (code < 128) {
    if ("ilI1.,:;'|! ".includes(ch)) return 0.36;
    if ("mwMW@#%&".includes(ch)) return 0.78;
    return 0.56;
  }
  return 1.02;
}

function measureTextPx(text, fontSize) {
  let sum = 0;
  for (const ch of text) sum += charWidthUnits(ch);
  return sum * fontSize;
}

function wrapChineseText(text, fontSize, maxWidthPx) {
  const limit = Math.max(maxWidthPx, fontSize * 4.0);
  const lines = [];
  let maxUsed = 0;
  const paras = text.split(/\r?\n/);

  for (const rawPara of paras) {
    const para = rawPara.trim();
    if (!para) continue;
    let cur = "";
    let curW = 0;
    for (const ch of para) {
      const cw = charWidthUnits(ch) * fontSize;
      if (cur && curW + cw > limit) {
        lines.push(cur.trimEnd());
        maxUsed = Math.max(maxUsed, curW);
        cur = ch.trimStart();
        curW = measureTextPx(cur, fontSize);
      } else {
        cur += ch;
        curW += cw;
      }
    }
    if (cur) {
      lines.push(cur.trimEnd());
      maxUsed = Math.max(maxUsed, curW);
    }
  }
  if (!lines.length) {
    return { lines: [text], maxUsed: measureTextPx(text, fontSize) };
  }
  return { lines, maxUsed };
}

function intersectArea(a, b) {
  const ix1 = Math.max(a.x, b.x);
  const iy1 = Math.max(a.y, b.y);
  const ix2 = Math.min(a.x + a.w, b.x + b.w);
  const iy2 = Math.min(a.y + a.h, b.y + b.h);
  if (ix2 <= ix1 || iy2 <= iy1) return 0;
  return (ix2 - ix1) * (iy2 - iy1);
}

function expandRect(r, pad) {
  return { x: r.x - pad, y: r.y - pad, w: r.w + 2 * pad, h: r.h + 2 * pad };
}

function clampRect(r, cw, ch, margin = 6) {
  const w = Math.min(r.w, Math.max(40, cw - 2 * margin));
  const h = Math.min(r.h, Math.max(24, ch - 2 * margin));
  const x = Math.min(Math.max(r.x, margin), Math.max(margin, cw - margin - w));
  const y = Math.min(Math.max(r.y, margin), Math.max(margin, ch - margin - h));
  return { x, y, w, h };
}

export function computeLayout(blocks, canvasW, canvasH, options = {}) {
  const {
    placementMode = "smart",
    fontScale = 1.0,
    minFontSize = 13,
    maxFontSize = 24,
  } = options;

  if (!blocks || !blocks.length) return [];

  const ordered = [...blocks].sort((a, b) => {
    const rowDiff = Math.round(a.rect.y / 20) - Math.round(b.rect.y / 20);
    return rowDiff !== 0 ? rowDiff : a.rect.x - b.rect.x;
  });

  const allSourceRects = ordered.map((b) => b.rect);
  const placedBadges = [];
  const results = [];
  const margin = 6;
  const gap = 6;

  for (let idx = 0; idx < ordered.length; idx++) {
    const blk = ordered[idx];
    const src = blk.rect;
    const rawFs = blk.lineHeight * 0.66 * fontScale;
    const fontSize = Math.round(Math.max(minFontSize, Math.min(maxFontSize, rawFs)));

    const padX = Math.max(8, fontSize * 0.48);
    const padY = Math.max(4, fontSize * 0.22);
    const lineH = fontSize * 1.28;

    let maxTextW;
    if (placementMode === "beside") {
      const availR = canvasW - (src.x + src.w) - gap - margin;
      const availL = src.x - gap - margin;
      maxTextW = Math.max(140, Math.min(canvasW * 0.42, Math.max(availR, availL, src.w * 1.15) - 2 * padX));
    } else if (placementMode === "overlay") {
      maxTextW = Math.max(src.w, fontSize * 6);
    } else {
      maxTextW = Math.min(Math.max(src.w * 1.15, fontSize * 10), canvasW * 0.62);
    }

    const { lines, maxUsed } = wrapChineseText(blk.translatedText, fontSize, maxTextW);
    const bw = Math.min(canvasW - 2 * margin, maxUsed + 2 * padX);
    const bh = lines.length * lineH + 2 * padY;

    if (placementMode === "overlay") {
      const chosen = clampRect({ x: src.x + src.w / 2 - bw / 2, y: src.y + src.h / 2 - bh / 2, w: bw, h: bh }, canvasW, canvasH, margin);
      placedBadges.push(chosen);
      results.push({
        source_text: blk.sourceText,
        translated_text: blk.translatedText,
        source_rect: { x: Math.round(src.x), y: Math.round(src.y), w: Math.round(src.w), h: Math.round(src.h) },
        badge_rect: { x: Math.round(chosen.x), y: Math.round(chosen.y), w: Math.round(chosen.w), h: Math.round(chosen.h) },
        font_size: fontSize,
        wrapped_lines: lines,
        anchor: "overlay",
        detected_lang: blk.detectedLang,
        bg_luminance: blk.bgLuminance ?? 180,
      });
      continue;
    }

    const candBelow = { x: src.x, y: src.y + src.h + gap, w: bw, h: bh };
    const candBelowCenter = { x: src.x + src.w / 2 - bw / 2, y: src.y + src.h + gap, w: bw, h: bh };
    const candRight = { x: src.x + src.w + gap, y: src.y + src.h / 2 - bh / 2, w: bw, h: bh };
    const candLeft = { x: src.x - bw - gap, y: src.y + src.h / 2 - bh / 2, w: bw, h: bh };
    const candAbove = { x: src.x, y: src.y - bh - gap, w: bw, h: bh };

    let candidates;
    if (placementMode === "below") {
      candidates = [
        ["below", candBelow, 0.0],
        ["below", candBelowCenter, 0.4],
        ["above", candAbove, 4.0],
        ["right", candRight, 5.0],
        ["left", candLeft, 6.0],
      ];
    } else if (placementMode === "beside") {
      candidates = [
        ["right", candRight, 0.0],
        ["left", candLeft, 1.2],
        ["below", candBelow, 3.0],
        ["above", candAbove, 4.5],
      ];
    } else {
      candidates = [
        ["below", candBelow, 0.0],
        ["right", candRight, 0.6],
        ["left", candLeft, 1.4],
        ["above", candAbove, 1.8],
        ["below", candBelowCenter, 2.2],
      ];
    }

    let bestScore = Infinity;
    let bestRect = clampRect(candBelow, canvasW, canvasH, margin);
    let bestAnchor = "below";

    for (const [anchorName, rawCand, baseBias] of candidates) {
      const outX = Math.max(0, margin - rawCand.x) + Math.max(0, rawCand.x + rawCand.w - (canvasW - margin));
      const outY = Math.max(0, margin - rawCand.y) + Math.max(0, rawCand.y + rawCand.h - (canvasH - margin));
      const oobPenalty = (outX + outY) * 0.08;

      const cand = clampRect(rawCand, canvasW, canvasH, margin);
      const area = Math.max(1, cand.w * cand.h);

      const selfPenalty = (intersectArea(cand, src) / area) * 40.0;

      let otherOverlap = 0;
      for (let j = 0; j < allSourceRects.length; j++) {
        if (j === idx) continue;
        otherOverlap += intersectArea(cand, allSourceRects[j]) / area;
      }
      const otherPenalty = otherOverlap * (placementMode === "smart" ? 18.0 : 4.0);

      let badgeOverlap = 0;
      for (const prev of placedBadges) {
        badgeOverlap += intersectArea(cand, expandRect(prev, 2)) / area;
      }
      const badgePenalty = badgeOverlap * 60.0;

      const dx = Math.max(0, Math.max(src.x - (cand.x + cand.w), cand.x - (src.x + src.w)));
      const dy = Math.max(0, Math.max(src.y - (cand.y + cand.h), cand.y - (src.y + src.h)));
      const distPenalty = Math.hypot(dx, dy) * 0.015;

      const score = baseBias + oobPenalty + selfPenalty + otherPenalty + badgePenalty + distPenalty;
      if (score < bestScore) {
        bestScore = score;
        bestRect = cand;
        bestAnchor = anchorName;
      }
    }

    // Deterministic de-overlap nudge against already placed badges
    for (let step = 0; step < 5; step++) {
      let collided = null;
      for (const prev of placedBadges) {
        if (intersectArea(bestRect, expandRect(prev, 2)) > 4) {
          collided = prev;
          break;
        }
      }
      if (!collided) break;
      const nudgedDown = clampRect({ x: bestRect.x, y: collided.y + collided.h + 4, w: bestRect.w, h: bestRect.h }, canvasW, canvasH, margin);
      if (intersectArea(nudgedDown, expandRect(collided, 1)) < intersectArea(bestRect, expandRect(collided, 1))) {
        bestRect = nudgedDown;
      } else {
        const nudgedRight = clampRect({ x: collided.x + collided.w + 6, y: bestRect.y, w: bestRect.w, h: bestRect.h }, canvasW, canvasH, margin);
        if (intersectArea(nudgedRight, expandRect(collided, 1)) < intersectArea(bestRect, expandRect(collided, 1))) {
          bestRect = nudgedRight;
        } else {
          break;
        }
      }
    }

    placedBadges.push(bestRect);
    results.push({
      source_text: blk.sourceText,
      translated_text: blk.translatedText,
      source_rect: { x: Math.round(src.x), y: Math.round(src.y), w: Math.round(src.w), h: Math.round(src.h) },
      badge_rect: { x: Math.round(bestRect.x), y: Math.round(bestRect.y), w: Math.round(bestRect.w), h: Math.round(bestRect.h) },
      font_size: fontSize,
      wrapped_lines: lines,
      anchor: bestAnchor,
      detected_lang: blk.detectedLang,
      bg_luminance: blk.bgLuminance ?? 180,
    });
  }

  return results;
}
