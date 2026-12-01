import { NextRequest, NextResponse } from 'next/server';

/**
 * Same-origin proxy to the MEMORA FastAPI backend.
 *
 *   /api/health        -> {MEMORA_BACKEND_URL}/health
 *   /api/v1/<anything> -> {MEMORA_BACKEND_URL}/api/v1/<anything>
 *
 * MEMORA_API_KEY is server-only (no NEXT_PUBLIC_ prefix): it is attached here and
 * never shipped to the browser. Bodies are streamed both ways, so uploads are not
 * buffered in this function.
 */
const BACKEND = (process.env.MEMORA_BACKEND_URL || '').replace(/\/+$/, '');
const API_KEY = process.env.MEMORA_API_KEY || '';
const FORWARD_REQUEST_HEADERS = ['content-type', 'accept', 'content-length'];
const FORWARD_RESPONSE_HEADERS = ['content-type', 'retry-after', 'cache-control'];

type Ctx = { params: Promise<{ path: string[] }> };

async function proxy(req: NextRequest, ctx: Ctx): Promise<Response> {
  const { path } = await ctx.params;
  const joined = path.map(encodeURIComponent).join('/');

  if (!BACKEND) {
    if (joined === 'health') {
      return NextResponse.json({ status: 'unconfigured', backend: false }, { status: 503 });
    }
    return NextResponse.json(
      { error: 'Backend not configured: set MEMORA_BACKEND_URL (and MEMORA_API_KEY) in the server environment.' },
      { status: 503 },
    );
  }

  const target = new URL(joined === 'health' ? `${BACKEND}/health` : `${BACKEND}/api/${joined}`);
  target.search = req.nextUrl.search;

  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = req.headers.get(name);
    if (value) headers.set(name, value);
  }
  if (API_KEY) headers.set('x-api-key', API_KEY);
  const clientIp = req.headers.get('x-forwarded-for')?.split(',')[0]?.trim() || req.headers.get('x-real-ip');
  if (clientIp) headers.set('x-forwarded-for', clientIp);

  const hasBody = !['GET', 'HEAD'].includes(req.method);
  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body: hasBody ? req.body : undefined,
      // Required by Node's fetch when streaming a request body.
      ...(hasBody ? { duplex: 'half' } : {}),
      cache: 'no-store',
      redirect: 'manual',
    } as RequestInit);
  } catch (error: any) {
    return NextResponse.json({ error: `Backend unreachable: ${error?.message || 'network error'}` }, { status: 502 });
  }

  const responseHeaders = new Headers();
  for (const name of FORWARD_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  return new Response(upstream.body, { status: upstream.status, headers: responseHeaders });
}

export const GET = proxy;
export const POST = proxy;
export const PUT = proxy;
export const PATCH = proxy;
export const DELETE = proxy;
