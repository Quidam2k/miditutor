import { useState } from 'react';
import { matchesSearch } from '../../../shared/pieceList';

/** #8269: type part of a title, then tap it (or Enter for the first). The list drops over the page and moves nothing. */
export function FindPiece({ pieces, onPick }: { pieces: { id: string; label: string }[]; onPick: (id: string) => void }) {
  const [query, setQuery] = useState('');
  const found = query.trim() ? pieces.filter((p) => matchesSearch(p.label, query)) : [];
  const pick = (id: string) => {
    setQuery('');
    onPick(id);
  };
  return (
    <div className="relative" onBlur={(e) => !e.currentTarget.contains(e.relatedTarget) && setQuery('')}>
      <input
        type="search"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && found.length) {
            e.currentTarget.blur();
            pick(found[0].id);
          } else if (e.key === 'Escape' && query) {
            e.stopPropagation(); // the Score tab's own Esc would turn his loop off
            setQuery('');
          }
        }}
        placeholder="Find a piece"
        aria-label="Find a piece"
        title="Type any part of a title, then pick it from the list. Enter opens the first one."
        data-testid="piece-search"
        className="w-32 rounded-md border border-gray-700 bg-gray-900 px-2 py-1 text-sm text-gray-200"
      />
      {query.trim() && (
        <div data-testid="piece-search-list" className="absolute left-0 top-full z-40 mt-1 max-h-80 w-72 overflow-y-auto rounded-md border border-gray-700 bg-gray-900 p-1 text-sm shadow-lg">
          {found.map((p) => (
            <button
              key={p.id}
              onClick={() => pick(p.id)}
              title="Open this piece."
              className="block w-full rounded px-2 py-2 text-left text-gray-100 hover:bg-gray-700"
            >
              {p.label}
            </button>
          ))}
          {!found.length && <p className="px-2 py-2 text-gray-400">No piece has “{query.trim()}” in its title.</p>}
        </div>
      )}
    </div>
  );
}
