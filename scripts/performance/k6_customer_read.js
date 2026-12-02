import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend } from 'k6/metrics';

// Safe, read-only customer journey. Never load-test financial mutation routes.
// Usage:
//   K6_BASE_URL=https://staging.example.test K6_TOKEN='<short-lived-test-token>' \
//     k6 run scripts/performance/k6_customer_read.js
const baseUrl = (__ENV.K6_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '');
const token = __ENV.K6_TOKEN || '';
const errors = new Rate('sereva_request_errors');
const apiLatency = new Trend('sereva_api_latency', true);

export const options = {
  stages: [
    { duration: '1m', target: 10 },
    { duration: '2m', target: 25 },
    { duration: '2m', target: 50 },
    { duration: '2m', target: 100 },
    { duration: '1m', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.01'],
    http_req_duration: ['p(95)<750'],
    sereva_request_errors: ['rate<0.01'],
  },
  discardResponseBodies: false,
};

export function setup() {
  if (!token) throw new Error('Set K6_TOKEN to a short-lived CUSTOMER token for a staging account.');
  if (!/^https?:\/\//i.test(baseUrl)) throw new Error('K6_BASE_URL must be an http(s) URL.');
  return { headers: { Authorization: `Bearer ${token}`, Accept: 'application/json' } };
}

export default function (data) {
  const profile = http.get(`${baseUrl}/api/customer/profile`, {
    headers: data.headers, tags: { endpoint: 'customer_profile' }, timeout: '10s',
  });
  const profileOk = check(profile, { 'profile returns 200': (r) => r.status === 200 });
  errors.add(!profileOk);
  apiLatency.add(profile.timings.duration, { endpoint: 'customer_profile' });

  const activity = http.get(`${baseUrl}/api/transactions?limit=20&offset=0`, {
    headers: data.headers, tags: { endpoint: 'customer_activity' }, timeout: '10s',
  });
  const activityOk = check(activity, {
    'activity returns 200': (r) => r.status === 200,
    'activity returns paginated shape': (r) => {
      try { const body = r.json(); return Array.isArray(body.items) && Number.isInteger(body.limit); }
      catch (_) { return false; }
    },
  });
  errors.add(!activityOk);
  apiLatency.add(activity.timings.duration, { endpoint: 'customer_activity' });
  sleep(1);
}
