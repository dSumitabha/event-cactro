import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';

// Config (override via: k6 run -e VUS=200 -e SEATS=10 -e CUSTOMER_COUNT=10 loadtests/booking_stress.js)
const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8000';
const SEATS = Number(__ENV.SEATS || 10);
const VUS = Number(__ENV.VUS || 50);
const CUSTOMER_COUNT = Number(__ENV.CUSTOMER_COUNT || 10);
const REQ_TIMEOUT = __ENV.REQ_TIMEOUT || '30s';
const MAX_DURATION = __ENV.MAX_DURATION || '120s';
const RUN_ID = __ENV.RUN_ID || `${Date.now()}-${Math.floor(Math.random() * 100000)}`;

// Custom metrics to distinguish every failure mode cleanly
const bookingsCreated = new Counter('bookings_created');
const bookingsRejectedFull = new Counter('bookings_rejected_full');
const http429Count = new Counter('http_429');
const http5xxCount = new Counter('http_5xx');
const httpTimeouts = new Counter('http_timeouts');
const httpConnErrors = new Counter('http_conn_errors');
const httpOtherErrors = new Counter('http_other_errors');
const bookingReqDuration = new Trend('booking_req_duration', true);

export const options = {
  setupTimeout: '120s',
  teardownTimeout: '60s',
  summaryTrendStats: ['avg', 'min', 'med', 'max', 'p(90)', 'p(95)', 'p(99)'],
  scenarios: {
    booking_stress: {
      executor: 'per-vu-iterations',
      vus: VUS,
      iterations: 1,
      maxDuration: MAX_DURATION,
      gracefulStop: '30s',
    },
  },
  thresholds: {
    bookings_created: [`count==${SEATS}`],
    bookings_rejected_full: [`count==${Math.max(VUS - SEATS, 0)}`],
    http_429: ['count==0'],
    http_5xx: ['count==0'],
    http_timeouts: ['count==0'],
    http_conn_errors: ['count==0'],
    http_other_errors: ['count==0'],
    dropped_iterations: ['count==0'],
  },
};

export function setup() {
  const password = 'K6StressTestPassword123!';
  const jsonHeaders = { 'Content-Type': 'application/json' };
  const setupParams = { headers: jsonHeaders, timeout: REQ_TIMEOUT, tags: { endpoint: 'setup' } };

  // 1. Register isolated Event Manager for this load level
  const mgrRes = http.post(
    `${BASE_URL}/api/auth/register`,
    JSON.stringify({
      name: `K6 Stress Manager ${VUS}`,
      email: `k6-stress-${RUN_ID}-mgr@example.com`,
      password,
      role: 'event_manager',
    }),
    setupParams
  );
  if (mgrRes.status !== 201) {
    throw new Error(`Manager register failed (${mgrRes.status}): ${mgrRes.body}`);
  }
  const managerToken = mgrRes.json('access_token');

  // 2. Create fresh event with controlled seat inventory
  const eventRes = http.post(
    `${BASE_URL}/api/events`,
    JSON.stringify({
      title: `K6 Stress Test ${VUS} VUs (${RUN_ID})`,
      location: 'Stress Test Arena',
      category: 'Benchmark',
      price: 100,
      total_seats: SEATS,
      event_date: '2026-12-30T18:00:00Z',
      last_booking_date: '2026-12-28T23:59:59Z',
    }),
    {
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${managerToken}`,
      },
      timeout: REQ_TIMEOUT,
      tags: { endpoint: 'setup' },
    }
  );
  if (eventRes.status !== 201) {
    throw new Error(`Event create failed (${eventRes.status}): ${eventRes.body}`);
  }
  const eventId = eventRes.json('id');

  // 3. Register isolated pool of customer accounts
  const customerTokens = [];
  for (let i = 0; i < CUSTOMER_COUNT; i++) {
    const custRes = http.post(
      `${BASE_URL}/api/auth/register`,
      JSON.stringify({
        name: `K6 Stress Customer ${i + 1}`,
        email: `k6-stress-${RUN_ID}-cust-${i}@example.com`,
        password,
        role: 'user',
      }),
      setupParams
    );
    if (custRes.status !== 201) {
      throw new Error(`Customer ${i} register failed (${custRes.status}): ${custRes.body}`);
    }
    customerTokens.push(custRes.json('access_token'));
  }

  const raceStartMs = Date.now();
  console.log(
    `[setup-meta] ${JSON.stringify({
      run_id: RUN_ID,
      event_id: eventId,
      vus: VUS,
      seats: SEATS,
      customer_count: CUSTOMER_COUNT,
      req_timeout: REQ_TIMEOUT,
      max_duration: MAX_DURATION,
      race_start_ms: raceStartMs,
    })}`
  );
  return { runId: RUN_ID, eventId, managerToken, customerTokens, raceStartMs };
}

export default function (data) {
  const token = data.customerTokens[(__VU - 1) % data.customerTokens.length];
  const res = http.post(
    `${BASE_URL}/api/bookings`,
    JSON.stringify({ event_id: data.eventId, seats: 1 }),
    {
      headers: {
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      timeout: REQ_TIMEOUT,
      tags: { endpoint: 'booking', vus_level: String(VUS) },
      responseCallback: http.expectedStatuses(201, 409),
    }
  );

  bookingReqDuration.add(res.timings.duration);

  check(res, {
    'booking status is 201 or 409': (r) => r.status === 201 || r.status === 409,
  });

  if (res.status === 201) {
    bookingsCreated.add(1);
  } else if (res.status === 409) {
    bookingsRejectedFull.add(1);
  } else if (res.status === 429) {
    http429Count.add(1);
  } else if (res.status >= 500) {
    http5xxCount.add(1);
  } else if (res.status === 0) {
    const errText = (res.error || '').toLowerCase();
    if (res.error_code === 1050 || errText.includes('timeout')) {
      httpTimeouts.add(1);
    } else {
      httpConnErrors.add(1);
    }
  } else {
    httpOtherErrors.add(1);
  }
}

export function teardown(data) {
  const raceEndMs = Date.now();
  const raceDurationMs = Math.max(raceEndMs - data.raceStartMs, 1);

  const eventRes = http.get(`${BASE_URL}/api/events/${data.eventId}`, {
    headers: { Authorization: `Bearer ${data.managerToken}` },
    timeout: REQ_TIMEOUT,
    tags: { endpoint: 'teardown' },
  });

  let availableSeats = null;
  let totalSeats = null;
  if (eventRes.status === 200) {
    const ev = eventRes.json();
    availableSeats = ev.available_seats;
    totalSeats = ev.total_seats;
    check(ev, {
      'available_seats is non-negative (no overselling)': (e) => e.available_seats >= 0,
      'available_seats is exactly 0': (e) => e.available_seats === 0,
    });
  }

  console.log(
    `[teardown-meta] ${JSON.stringify({
      run_id: data.runId,
      event_id: data.eventId,
      vus: VUS,
      race_duration_ms: raceDurationMs,
      available_seats: availableSeats,
      total_seats: totalSeats,
      teardown_status: eventRes.status,
    })}`
  );
}
