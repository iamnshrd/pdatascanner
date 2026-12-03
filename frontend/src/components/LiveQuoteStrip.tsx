import { fmtCents, fmtUsd } from '../format';
import type { LiveBookQuote } from '../types';

interface LiveQuoteStripProps {
  quote: LiveBookQuote;
}

export function LiveQuoteStrip({ quote }: LiveQuoteStripProps) {
  if (quote.error) {
    return <div className="live-quote-strip error">Live error: {quote.error}</div>;
  }
  return (
    <div className="live-quote-strip">
      <strong>LIVE</strong>
      <span>
        bid {fmtCents(quote.best_bid)} ({fmtUsd(quote.bid_size_usd)})
      </span>
      <span>/</span>
      <span>
        ask {fmtCents(quote.best_ask)} ({fmtUsd(quote.ask_size_usd)})
      </span>
      <span>спред {fmtCents(quote.spread)}</span>
    </div>
  );
}
