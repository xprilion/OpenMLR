import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { PaperStudio } from './PaperStudio';
import { api } from '../../api';

const chat = { currentConvUuid: 'conv-1', effectiveTurnActive: false, resources: [], setInputText: vi.fn() };
const project = { setMainTab: vi.fn(), triggerFileTreeRefresh: vi.fn() };
vi.mock('../../context/ChatContext', () => ({ useChat: () => chat }));
vi.mock('../../context/ProjectContext', () => ({ useProject: () => project }));
vi.mock('../../api', () => ({ api: { getPaper: vi.fn(), savePaperSection: vi.fn(), exportPaper: vi.fn() } }));
const snapshot = {
  paper: { title: 'Measured research', outline: [{ id: 'intro', title: 'Introduction' }], sections: { intro: 'Verified findings [@source].' }, bibliography: [] },
  draft: '# Measured research\n\n## Introduction\nVerified findings [@source].',
  checks: { ready: true, sections_written: 1, sections_total: 1, blockers: [], warnings: ['Verify sources against evidence.'] },
};

beforeEach(() => {
  vi.resetAllMocks(); sessionStorage.clear(); chat.effectiveTurnActive = false;
  vi.mocked(api.getPaper).mockResolvedValue(snapshot);
  vi.mocked(api.savePaperSection).mockResolvedValue({ ok: true });
});

describe('persisted manuscript', () => {
  it('shows an honest empty state and sends planning to the agent', async () => {
    vi.mocked(api.getPaper).mockResolvedValue({ paper: null, draft: '', checks: {} });
    render(<PaperStudio />);
    fireEvent.click(await screen.findByText('Plan a paper'));
    expect(chat.setInputText).toHaveBeenCalledWith(expect.stringContaining('research question'));
    expect(project.setMainTab).toHaveBeenCalledWith('agent');
    expect(screen.queryByText(/3.4x/)).not.toBeInTheDocument();
  });
  it('loads the saved manuscript and saves a section with its previous version', async () => {
    render(<PaperStudio />);
    const editor = await screen.findByRole('textbox', { name: 'Section content' });
    await waitFor(() => expect(editor).toHaveValue('Verified findings [@source].'));
    fireEvent.change(editor, { target: { value: 'Revised measured findings.' } });
    expect(screen.getByText(/Unsaved revision/)).toBeInTheDocument();
    vi.mocked(api.getPaper).mockResolvedValue({ ...snapshot, paper: { ...snapshot.paper, sections: { intro: 'Revised measured findings.' } } });
    fireEvent.click(screen.getByText('Save revision'));
    await waitFor(() => expect(api.savePaperSection).toHaveBeenCalledWith('conv-1', 'intro', 'Revised measured findings.', 'Verified findings [@source].'));
    await waitFor(() => expect(screen.getByText('Save revision')).toBeDisabled());
  });
  it('retains unsaved edits when the view is reopened', async () => {
    const { unmount } = render(<PaperStudio />);
    const editor = await screen.findByRole('textbox', { name: 'Section content' });
    await waitFor(() => expect(editor).toHaveValue('Verified findings [@source].'));
    fireEvent.change(editor, { target: { value: 'Unsaved work' } });
    unmount(); render(<PaperStudio />);
    expect(await screen.findByRole('textbox', { name: 'Section content' })).toHaveValue('Unsaved work');
  });
  it('preserves a revision when the server reports a conflict', async () => {
    vi.mocked(api.savePaperSection).mockRejectedValue(new Error('This section changed. Reload it before saving your revision.'));
    render(<PaperStudio />);
    const editor = await screen.findByRole('textbox', { name: 'Section content' });
    await waitFor(() => expect(editor).toHaveValue('Verified findings [@source].'));
    fireEvent.change(editor, { target: { value: 'My revision' } });
    fireEvent.click(screen.getByText('Save revision'));
    expect(await screen.findByRole('alert')).toHaveTextContent('This section changed');
    expect(editor).toHaveValue('My revision');
  });
  it('disables editing while the agent works', async () => {
    chat.effectiveTurnActive = true;
    render(<PaperStudio />);
    expect(await screen.findByRole('textbox', { name: 'Section content' })).toHaveAttribute('readonly');
  });
});
