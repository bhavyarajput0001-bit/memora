import { NextRequest, NextResponse } from 'next/server';

/**
 * Serverless proxy for file ingestion.
 *
 * Forwards multipart uploads to the MEMORA backend (Render or local).
 * Set MEMORA_BACKEND_URL in the Vercel project env to point at the
 * FastAPI backend, e.g. https://memora-backend.onrender.com
 *
 * Set MEMORA_API_KEY (server-only) to the same value as the backend's
 * MEMORA_API_KEY; it is attached here and never exposed to the browser.
 *
 * Returning a relative URL (no NEXT_PUBLIC_API_BASE_URL) keeps this
 * same-origin, so the browser CSP (connect-src 'self') allows it.
 */
const BACKEND = (process.env.MEMORA_BACKEND_URL || '').replace(/\/+$/, '');
// Server-only secret (no NEXT_PUBLIC_ prefix) so it never reaches the browser.
const API_KEY = process.env.MEMORA_API_KEY || '';

export const runtime = 'nodejs';

export async function POST(req: NextRequest) {
  if (!BACKEND) {
    return NextResponse.json(
      { success: false, error: 'Backend not configured (set MEMORA_BACKEND_URL)' },
      { status: 503 }
    );
  }

  try {
    const body = Buffer.from(await req.arrayBuffer());
    const res = await fetch(`${BACKEND}/api/v1/ingest/file`, {
      method: 'POST',
      headers: {
        'Content-Type': req.headers.get('content-type') || 'multipart/form-data',
        ...(API_KEY ? { 'X-API-Key': API_KEY } : {}),
      },
      body,
    });
    const json = await res.json().catch(() => ({}));
    return NextResponse.json(json, { status: res.status });
  } catch (error: any) {
    return NextResponse.json(
      { success: false, error: `Ingestion proxy failed: ${error?.message || 'unknown'}` },
      { status: 502 }
    );
  }
}
