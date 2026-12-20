import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { beforeEach, afterEach, describe, it, expect, vi } from 'vitest';
import { PdfViewer } from '../components/PdfViewer';
import { getDocument } from 'pdfjs-dist';

vi.mock('pdfjs-dist', () => ({ GlobalWorkerOptions: {}, getDocument: vi.fn() }));
vi.mock('pdfjs-dist/build/pdf.worker.min.mjs?url', () => ({ default: 'fixture-worker-url' }));
const renderPage = vi.fn(() => ({ promise: Promise.resolve(), cancel: vi.fn() }));
const document = { numPages: 2, getPage: vi.fn(async () => ({ getViewport: () => ({ width: 600, height: 800 }), render: renderPage })) };

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({} as CanvasRenderingContext2D);
  vi.mocked(getDocument).mockReturnValue({ promise: Promise.resolve(document), destroy: vi.fn(async () => {}) } as unknown as ReturnType<typeof getDocument>);
});
afterEach(() => vi.restoreAllMocks());

describe('compiled PDF viewer', () => {
  it('renders actual document pages with working pagination', async () => {
    render(<PdfViewer src="/api/project/paper.pdf" />);
    expect(await screen.findByText('Page 1 / 2')).toBeInTheDocument();
    await waitFor(() => expect(renderPage).toHaveBeenCalled());
    fireEvent.click(screen.getByText('Next page'));
    await waitFor(() => expect(document.getPage).toHaveBeenLastCalledWith(2));
    expect(screen.getByText('Page 2 / 2')).toBeInTheDocument();
    expect(screen.getByText('Next page')).toBeDisabled();
  });
  it('reports a PDF load failure instead of leaving a blank view', async () => {
    vi.mocked(getDocument).mockReturnValue({ promise: Promise.reject(new Error('PDF not found')), destroy: vi.fn(async () => {}) } as unknown as ReturnType<typeof getDocument>);
    render(<PdfViewer src="/api/project/missing.pdf" />);
    expect(await screen.findByRole('alert')).toHaveTextContent('PDF not found');
  });
});
