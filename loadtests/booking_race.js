import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

// Config (override anytime via: k6 run -e SEATS=10 -e VUS=50 loadtests/booking_race.js)
const BASE_URL = __ENV.BASE_URL || 'http://127.0.0.1:8000';
const SEATS = Number(__ENV.SEATS || 10);
const VUS = Number(__ENV.VUS || 50);
const CUSTOMER_COUNT = Number(__ENV.CUSTOMER_COUNT || 10);

// Custom metrics so expected 409 ("sold out") responses are tracked clearly
const bookingsCreated = new Counter('bookings_created');
const bookingsRejectedFull = new Counter('bookings_rejected_full');
const bookingsUnexpected = new Counter('bookings_unexpected');

// Treat 201 and 409 as expected outcomes for the booking request
const bookingParams = (token) => ({
  headers: {
    'Content-Type': 'application/json',
    Authorization: `Bearer ${token}`,
  },
  responseCallback: http.expectedStatuses(201, 409),
});

export const options = {
  setupTimeout: '120s',
  scenarios: {
    booking_race: {
      executor: 'per-vu-iterations',
      vus: VUS,
      iterations: 1, // All 50 VUs fire POST /api/bookings at the same time
      maxDuration: '60s',
    },
  },
  thresholds: {
    // Core overselling proof: exactly SEATS succeed, rest get 409, zero unexpected errors
    bookings_created: [`count==${SEATS}`],
    bookings_rejected_full: [`count==${VUS - SEATS}`],
    bookings_unexpected: ['count==0'],
    http_req_failed: ['rate==0'],
  },
};

export function setup() {
  const runId = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
  const password = 'K6LoadTestPassword123!';
  const jsonHeaders = { 'Content-Type': 'application/json' };

  // 1. Register an Event Manager
  const mgrRes = http.post(
    `${BASE_URL}/api/auth/register`,
    JSON.stringify({
      name: 'K6 Manager',
      email: `k6-mgr-${runId}@example.com`,
      password,
      role: 'event_manager',
    }),
    { headers: jsonHeaders }
  );
  if (mgrRes.status !== 201) {
    throw new Error(`Manager register failed (${mgrRes.status}): ${mgrRes.body}`);
  }
  const managerToken = mgrRes.json('access_token');

  // 2. Create an event with exactly SEATS seats
  const eventRes = http.post(
    `${BASE_URL}/api/events`,
    JSON.stringify({
      title: `K6 Race Test ${runId}`,
      location: 'Load Test Arena',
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
    }
  );
  if (eventRes.status !== 201) {
    throw new Error(`Event create failed (${eventRes.status}): ${eventRes.body}`);
  }
  const eventId = eventRes.json('id');

  // 3. Register a pool of customer accounts
  const customerTokens = [];
  for (let i = 0; i < CUSTOMER_COUNT; i++) {
    const custRes = http.post(
      `${BASE_URL}/api/auth/register`,
      JSON.stringify({
        name: `K6 Customer ${i + 1}`,
        email: `k6-cust-${runId}-${i}@example.com`,
        password,
        role: 'user',
      }),
      { headers: jsonHeaders }
    );
    if (custRes.status !== 201) {
      throw new Error(`Customer register failed (${custRes.status}): ${custRes.body}`);
    }
    customerTokens.push(custRes.json('access_token'));
  }

  console.log(
    `[setup] runId=${runId} | event=${eventId} | seats=${SEATS} | VUs=${VUS} | customers=${CUSTOMER_COUNT}`
  );
  return { runId, eventId, managerToken, customerTokens };
}

export default function (data) {
  const token = data.customerTokens[(__VU - 1) % data.customerTokens.length];
  const res = http.post(
    `${BASE_URL}/api/bookings`,
    JSON.stringify({ event_id: data.eventId, seats: 1 }),
    bookingParams(token)
  );

  check(res, {
    'status is 201 (booked) or 409 (sold out)': (r) => r.status === 201 || r.status === 409,
  });

  if (res.status === 201) {
    bookingsCreated.add(1);
  } else if (res.status === 409) {
    bookingsRejectedFull.add(1);
  } else {
    bookingsUnexpected.add(1);
    console.error(`Unexpected status ${res.status}: ${res.body}`);
  }
}

export function teardown(data) {
  const authHeaders = { Authorization: `Bearer ${data.managerToken}` };
  const eventRes = http.get(`${BASE_URL}/api/events/${data.eventId}`, { headers: authHeaders });
  if (eventRes.status === 200) {
    const ev = eventRes.json();
    console.log(
      `[teardown] Final seats -> available_seats=${ev.available_seats} / total_seats=${ev.total_seats}`
    );
    check(ev, {
      'available_seats is exactly 0 (no overselling)': (e) => e.available_seats === 0,
    });
  }
}
