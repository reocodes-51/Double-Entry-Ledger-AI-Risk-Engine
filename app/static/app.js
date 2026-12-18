function fmtMoney(cents) {
  return "$" + (Number(cents || 0) / 100).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function genKey() {
  return "idem-" + crypto.randomUUID().slice(0, 12);
}

async function fetchJSON(url, opts = {}) {
  const res = await fetch(url, opts);
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.detail || "Request failed");
  }
  return data;
}

async function loadAll() {
  const [accounts, txs, reconcile, metrics] = await Promise.all([
    fetchJSON("/api/v1/accounts"),
    fetchJSON("/api/v1/transactions?limit=15"),
    fetchJSON("/api/v1/ledger/reconcile"),
    fetchJSON("/api/v1/risk/metrics"),
  ]);

  // KPIs
  document.getElementById("kpi-drift").textContent = fmtMoney(reconcile.total_balance_drift_cents);
  document.getElementById("kpi-balanced").textContent = reconcile.is_balanced
    ? `Balanced (Debits = Credits = ${fmtMoney(reconcile.total_debits_cents)})`
    : `IMBALANCE DETECTED (${reconcile.account_drift_count} accounts)`;
  document.getElementById("kpi-tx").textContent = reconcile.total_transactions;
  document.getElementById("kpi-entries").textContent = `${reconcile.total_entries} ledger entries`;
  document.getElementById("kpi-acc").textContent = `${(metrics.accuracy * 100).toFixed(1)}%`;
  document.getElementById("kpi-auc").textContent = `ROC-AUC: ${metrics.roc_auc.toFixed(3)} | F1: ${metrics.f1_score.toFixed(3)}`;
  document.getElementById("kpi-accounts").textContent = accounts.length;

  // Accounts table & selects
  const tbody = document.getElementById("accounts-tbody");
  const srcSel = document.getElementById("tx-source");
  const dstSel = document.getElementById("tx-dest");
  const prevSrc = srcSel.value;
  const prevDst = dstSel.value;

  tbody.innerHTML = "";
  srcSel.innerHTML = "";
  dstSel.innerHTML = "";

  accounts.forEach((acc, idx) => {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="py-2.5">
        <div class="font-medium text-white">${acc.name}</div>
        <div class="text-xs text-slate-500 mono">${acc.id}</div>
      </td>
      <td class="py-2.5 text-xs text-slate-300">${acc.account_type}</td>
      <td class="py-2.5 text-xs text-slate-400 mono">v${acc.version}</td>
      <td class="py-2.5 text-right font-semibold text-emerald-400 mono">${fmtMoney(acc.balance_cents)}</td>
    `;
    tbody.appendChild(tr);

    const opt1 = new Option(`${acc.name} (${fmtMoney(acc.balance_cents)})`, acc.id);
    const opt2 = new Option(`${acc.name} (${fmtMoney(acc.balance_cents)})`, acc.id);
    srcSel.add(opt1);
    dstSel.add(opt2);
    if (idx === 0 && !prevSrc) srcSel.value = acc.id;
    if (idx === 1 && !prevDst) dstSel.value = acc.id;
  });

  if (prevSrc) srcSel.value = prevSrc;
  if (prevDst) dstSel.value = prevDst;

  // Transactions table
  const txBody = document.getElementById("tx-tbody");
  txBody.innerHTML = "";
  txs.forEach((tx) => {
    const amount = tx.entries.length ? tx.entries[0].amount_cents : 0;
    const badgeColor =
      tx.status === "POSTED"
        ? "bg-emerald-500/15 text-emerald-400"
        : tx.status === "FLAGGED"
        ? "bg-amber-500/15 text-amber-400"
        : "bg-rose-500/15 text-rose-400";
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td class="py-2.5">
        <div class="text-white font-medium">${tx.description || tx.tx_type}</div>
        <div class="text-xs text-slate-500 mono">${tx.idempotency_key}</div>
      </td>
      <td class="py-2.5"><span class="px-2 py-0.5 text-xs rounded-full ${badgeColor}">${tx.status}</span></td>
      <td class="py-2.5 mono text-xs ${tx.risk_score >= 0.6 ? "text-amber-400" : "text-slate-300"}">${(tx.risk_score * 100).toFixed(1)}%</td>
      <td class="py-2.5 text-right mono text-white">${fmtMoney(amount)}</td>
    `;
    txBody.appendChild(tr);
  });
}

document.getElementById("form-account").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = document.getElementById("acc-name").value.trim();
  const account_type = document.getElementById("acc-type").value;
  const dollars = parseFloat(document.getElementById("acc-balance").value || "0");
  await fetchJSON("/api/v1/accounts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name,
      account_type,
      initial_balance_cents: Math.round(dollars * 100),
    }),
  });
  document.getElementById("acc-name").value = "";
  await loadAll();
});

document.getElementById("form-transfer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fb = document.getElementById("transfer-feedback");
  const source_account_id = document.getElementById("tx-source").value;
  const destination_account_id = document.getElementById("tx-dest").value;
  const amount_cents = Math.round(parseFloat(document.getElementById("tx-amount").value) * 100);
  const description = document.getElementById("tx-desc").value.trim();
  const idemKey = document.getElementById("tx-idem").value.trim();

  try {
    const res = await fetchJSON("/api/v1/transfers", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Idempotency-Key": idemKey,
      },
      body: JSON.stringify({
        source_account_id,
        destination_account_id,
        amount_cents,
        description,
      }),
    });
    fb.className = "mt-3 p-3 rounded-lg text-xs border bg-emerald-500/10 border-emerald-500/30 text-emerald-300";
    fb.textContent = res.idempotent_replay
      ? `Idempotent Replay! Returned cached tx ${res.transaction_id.slice(0, 8)} without mutating balances.`
      : `Posted tx ${res.transaction_id.slice(0, 8)} | Risk: ${(res.risk.risk_score * 100).toFixed(1)}% (${res.risk.decision})`;
    fb.classList.remove("hidden");
    await loadAll();
  } catch (err) {
    fb.className = "mt-3 p-3 rounded-lg text-xs border bg-rose-500/10 border-rose-500/30 text-rose-300";
    fb.textContent = err.message;
    fb.classList.remove("hidden");
  }
});

document.getElementById("btn-new-key").addEventListener("click", () => {
  document.getElementById("tx-idem").value = genKey();
});
document.getElementById("btn-refresh").addEventListener("click", loadAll);
document.getElementById("btn-reconcile").addEventListener("click", loadAll);

document.getElementById("tx-idem").value = genKey();
loadAll();
