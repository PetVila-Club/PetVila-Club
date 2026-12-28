import { useRef, useState, type CSSProperties } from 'react';
import { dragFocus, FRAME_RATIO, isWhole, type FramedMedia, type Framing } from '../lib/framing';
import './framing.css';

export { AUTO_FRAMING, framingFields, isWhole, type Framing } from '../lib/framing';

export function framedStyle(m: FramedMedia): CSSProperties {
  return isWhole(m) ? { position: 'relative', objectFit: 'contain' }
    : { position: 'relative', objectFit: 'cover', objectPosition: `${m.focus_x}% ${m.focus_y}%` };
}

/** Foto no encaixe escolhido. Quem usa dá a moldura (position: relative e overflow: hidden). */
export function FramedImage({ media, src, alt, loading }: { media: FramedMedia; src: string; alt: string; loading?: 'eager' | 'lazy' }) {
  return (
    <>
      {isWhole(media) && <img className="framed-bg" src={src} alt="" aria-hidden="true" loading={loading} decoding="async" />}
      <img src={src} alt={alt} style={framedStyle(media)} loading={loading} decoding="async" />
    </>
  );
}

/** Prévia da moldura: arrastar a foto (ou usar a barra) escolhe a parte que aparece; ou mostra a foto inteira. */
export function FramingEditor({ src, value, onChange }: { src: string; value: Framing; onChange: (f: Framing) => void }) {
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);
  const [failed, setFailed] = useState(false);
  const drag = useRef<{ x: number; y: number; from: Framing } | null>(null);
  if (failed) return <p className="framing__hint">Não deu para mostrar a prévia desta foto neste aparelho.</p>;

  const media = { ...value, ...size };
  const whole = isWhole(media);
  const ratio = size ? size.width / size.height : FRAME_RATIO;
  const vertical = ratio < FRAME_RATIO;
  const axis = vertical ? 'focus_y' : 'focus_x';
  const movable = !whole && Math.abs(ratio - FRAME_RATIO) > 0.01;
  const setFocus = (v: number) => onChange({ ...value, fit: 'cover', [axis]: Math.round(v) });

  return (
    <div className="framing">
      <div className={`framing__frame${movable ? ' is-movable' : ''}`} style={{ aspectRatio: FRAME_RATIO }}
        onPointerDown={(e) => {
          if (!movable) return;
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY, from: value };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d) return;
          const { clientWidth: w, clientHeight: h } = e.currentTarget;
          setFocus(vertical ? dragFocus(d.from.focus_y, e.clientY - d.y, w / ratio - h)
            : dragFocus(d.from.focus_x, e.clientX - d.x, h * ratio - w));
        }}
        onPointerUp={() => { drag.current = null; }} onPointerCancel={() => { drag.current = null; }}>
        {whole && <img className="framed-bg" src={src} alt="" aria-hidden="true" />}
        <img src={src} alt="Prévia na moldura" draggable={false} style={framedStyle(media)} onError={() => setFailed(true)}
          onLoad={(e) => setSize({ width: e.currentTarget.naturalWidth, height: e.currentTarget.naturalHeight })} />
      </div>
      <div className="framing__modes" role="group" aria-label="Encaixe da foto na moldura">
        <button type="button" aria-pressed={!whole} onClick={() => onChange({ ...value, fit: 'cover' })}>Preencher a moldura</button>
        <button type="button" aria-pressed={whole} onClick={() => onChange({ ...value, fit: 'contain' })}>Foto inteira</button>
      </div>
      {movable && (
        <label className="framing__range">
          <span>Arraste a foto ou use a barra para escolher a parte que aparece.</span>
          <input type="range" min={0} max={100} value={value[axis]} onChange={(e) => setFocus(Number(e.target.value))}
            aria-label={vertical ? 'Posição da foto, do alto para baixo' : 'Posição da foto, da esquerda para a direita'} />
        </label>
      )}
    </div>
  );
}
