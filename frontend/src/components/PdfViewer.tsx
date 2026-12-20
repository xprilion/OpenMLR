import { useEffect, useRef, useState } from 'react';
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';

GlobalWorkerOptions.workerSrc = workerUrl;

export function PdfViewer({ src }: Readonly<{ src: string }>) {
  const [pdf, setPdf] = useState<PDFDocumentProxy | null>(null);
  const [pageNumber, setPageNumber] = useState(1);
  const [zoom, setZoom] = useState(1);
  const [width, setWidth] = useState(700);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const container = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    let active = true;
    setPdf(null); setPageNumber(1); setError(''); setLoading(true);
    const task = getDocument({ url: src });
    task.promise.then((document) => { if (active) setPdf(document); })
      .catch((err: Error) => { if (active) { setError(err.message); setLoading(false); } });
    return () => { active = false; void task.destroy(); };
  }, [src]);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const measure = () => setWidth(Math.max(200, element.clientWidth - 32));
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!pdf) return;
    let active = true;
    let render: RenderTask | undefined;
    setLoading(true); setError('');
    const draw = async () => {
      const page = await pdf.getPage(pageNumber);
      if (!active || !canvas.current) return;
      const surface = canvas.current;
      const context = surface.getContext('2d');
      if (!context) throw new Error('PDF rendering is unavailable. Use Open PDF or Download.');
      const viewport = page.getViewport({ scale: width / page.getViewport({ scale: 1 }).width * zoom });
      const density = Math.min(window.devicePixelRatio || 1, 2);
      surface.width = Math.floor(viewport.width * density);
      surface.height = Math.floor(viewport.height * density);
      surface.style.width = `${viewport.width}px`;
      surface.style.height = `${viewport.height}px`;
      render = page.render({ canvas: surface, canvasContext: context, viewport, transform: [density, 0, 0, density, 0, 0] });
      await render.promise;
      if (active) setLoading(false);
    };
    void draw().catch((err: Error) => { if (active) { setError(err.message); setLoading(false); } });
    return () => { active = false; render?.cancel(); };
  }, [pdf, pageNumber, zoom, width]);

  const button = 'px-2 py-1 border border-border rounded hover:bg-surface-hover disabled:opacity-40';
  return (
    <div className="flex flex-col flex-1 min-h-0">
      <div className="flex items-center justify-center gap-3 p-2 border-b border-border text-sm">
        <button className={button} disabled={!pdf || pageNumber === 1} onClick={() => setPageNumber((n) => n - 1)}>Previous page</button>
        <span role="status">Page {pageNumber} / {pdf?.numPages || '…'}</span>
        <button className={button} disabled={!pdf || pageNumber === pdf.numPages} onClick={() => setPageNumber((n) => n + 1)}>Next page</button>
        <button className={button} aria-label="Zoom out PDF" disabled={zoom <= 0.5} onClick={() => setZoom((z) => z - 0.25)}>−</button>
        <button className={button} aria-label="Zoom in PDF" disabled={zoom >= 2} onClick={() => setZoom((z) => z + 0.25)}>+</button>
      </div>
      <div ref={container} className="flex-1 min-h-0 overflow-auto bg-black/20 p-4">
        {loading && <p role="status" className="text-text-dim mb-3">Rendering compiled PDF…</p>}
        {error && <p role="alert" className="text-error mb-3">{error}</p>}
        <canvas ref={canvas} aria-label={`Compiled PDF page ${pageNumber}`} className={`mx-auto shadow-lg ${error || !pdf ? 'hidden' : ''}`} />
      </div>
    </div>
  );
}
