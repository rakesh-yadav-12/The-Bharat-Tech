const CSRF = document.querySelector('meta[name=csrf-token]').content;

// scroll reveal
const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } }), { threshold: .15 });
document.querySelectorAll('.reveal').forEach(el => io.observe(el));

// Razorpay checkout
async function startPayment(orderUrl, label) {
  const r = await fetch(orderUrl, { method: 'POST', headers: { 'X-CSRFToken': CSRF } });
  const o = await r.json();
  if (o.error) { alert(o.error); return; }
  new Razorpay({
    key: o.key, amount: o.amount, currency: 'INR', name: 'The Bharat Tech', description: label,
    order_id: o.order_id, prefill: o.prefill, theme: { color: '#ff9933' },
    handler: async resp => {
      const v = await fetch('/payment/verify', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF }, body: JSON.stringify(resp) });
      const j = await v.json();
      j.ok ? location.reload() : alert(j.error || 'Verification failed');
    }
  }).open();
}

// AI chatbot
(() => {
  const box = document.getElementById('chatBox'), log = document.getElementById('chatLog'), inp = document.getElementById('chatInput');
  const hist = [];
  document.getElementById('chatBtn').onclick = () => box.classList.toggle('d-none');
  document.getElementById('chatClose').onclick = () => box.classList.add('d-none');
  const add = (t, c) => { const d = document.createElement('div'); d.className = 'msg ' + c; d.textContent = t; log.appendChild(d); log.scrollTop = log.scrollHeight; return d; };
  async function send() {
    const t = inp.value.trim(); if (!t) return;
    inp.value = ''; add(t, 'user'); hist.push({ role: 'user', content: t });
    const w = add('…', 'bot');
    try {
      const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF }, body: JSON.stringify({ messages: hist }) });
      const j = await r.json(); w.textContent = j.reply; hist.push({ role: 'assistant', content: j.reply });
    } catch (e) { w.textContent = 'Connection problem. Please try WhatsApp.'; }
  }
  document.getElementById('chatSend').onclick = send;
  inp.addEventListener('keydown', e => { if (e.key === 'Enter') send(); });
})();
