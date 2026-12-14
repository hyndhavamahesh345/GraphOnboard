import React from 'react';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RepoCard } from './repo-list';
import type { Repository } from '@/lib/api-client';

vi.mock('next/link', () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

const baseRepo: Repository = {
  id: 'repo-1',
  github_url: 'https://github.com/pallets/click',
  github_owner: 'pallets',
  github_name: 'click',
  status: 'completed',
  total_files: 135,
  total_chunks: 2497,
  languages: ['python'],
  created_at: '2026-12-14T12:00:00Z',
};

describe('RepoCard partial vs completed status UX', () => {
  it('renders Ready and enables Chat, Learn, and Graph when completed', () => {
    render(<RepoCard repo={baseRepo} onDelete={vi.fn()} allowDelete={true} />);

    expect(screen.getByText('Ready')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Chat' })).toHaveAttribute('href', '/repos/repo-1/chat');
    expect(screen.getByRole('link', { name: 'Learn' })).toHaveAttribute('href', '/repos/repo-1/learn');
    expect(screen.getByRole('link', { name: 'Graph' })).toHaveAttribute('href', '/repos/repo-1/learn?tab=graph');
    expect(screen.queryByText(/Partial index/i)).not.toBeInTheDocument();
  });

  it('renders Partial, disables Chat, enables Learn & Graph, and explains missing AI capabilities', () => {
    render(
      <RepoCard
        repo={{ ...baseRepo, status: 'partial' }}
        onDelete={vi.fn()}
        allowDelete={true}
      />
    );

    expect(screen.getByText('Partial')).toBeInTheDocument();
    expect(screen.queryByText('Ready')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Chat' })).toHaveAttribute('href', '#');
    expect(screen.getByRole('link', { name: 'Chat' })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('link', { name: 'Learn' })).toHaveAttribute('href', '/repos/repo-1/learn');
    expect(screen.getByRole('link', { name: 'Graph' })).toHaveAttribute('href', '/repos/repo-1/learn?tab=graph');
    expect(
      screen.getByText(/semantic search and AI chat are unavailable/i)
    ).toBeInTheDocument();
  });
});
