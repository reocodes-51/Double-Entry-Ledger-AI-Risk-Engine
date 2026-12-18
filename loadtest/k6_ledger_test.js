import http from "k6/http";
import { check, sleep } from "k6";
import { uuidv4 } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

const BASE_URL = __ENV.BASE_URL || "http://127.0.0.1:8000";

export const options = {
  stages: [
    { duration: "10s", target: 50 },
    { duration: "20s", target: 200 },
    { duration: "20s", target: 200 },
    { duration: "10s", target: 0 },
  ],
  thresholds: {
    http_req_duration: ["p(95)<50"],
    http_req_failed: ["rate<0.01"],
  },
};

export function setup() {
  const accounts = [];
  for (let i = 0; i < 10; i++) {
    const res = http.post(
      `${BASE_URL}/api/v1/accounts`,
      JSON.stringify({
        name: `k6-load-account-${i}`,
        account_type: "USER_WALLET",
        initial_balance_cents: 10000000, // $100,000.00
      }),
      { headers: { "Content-Type": "application/json" } }
    );
    check(res, { "account created": (r) => r.status === 201 });
    accounts.push(res.json("id"));
  }
  return { accounts };
}

export default function (data) {
  const accounts = data.accounts;
  const srcIdx = Math.floor(Math.random() * accounts.length);
  let dstIdx = Math.floor(Math.random() * accounts.length);
  if (dstIdx === srcIdx) {
    dstIdx = (srcIdx + 1) % accounts.length;
  }

  const payload = JSON.stringify({
    source_account_id: accounts[srcIdx],
    destination_account_id: accounts[dstIdx],
    amount_cents: 100 + Math.floor(Math.random() * 900),
    description: "k6 concurrent stress transfer",
    bypass_risk_block: true,
  });

  const headers = {
    "Content-Type": "application/json",
    "Idempotency-Key": `k6-${__VU}-${__ITER}-${uuidv4()}`,
  };

  const res = http.post(`${BASE_URL}/api/v1/transfers`, payload, { headers });
  check(res, {
    "transfer posted (201)": (r) => r.status === 201,
  });
  sleep(0.05);
}

export function teardown() {
  const res = http.get(`${BASE_URL}/api/v1/ledger/reconcile`);
  const report = res.json();
  console.log(
    `Reconciliation: is_balanced=${report.is_balanced}, drift=${report.total_balance_drift_cents} cents, tx=${report.total_transactions}`
  );
  if (!report.is_balanced || report.total_balance_drift_cents !== 0) {
    throw new Error(`BALANCE DRIFT DETECTED: ${JSON.stringify(report)}`);
  }
}
