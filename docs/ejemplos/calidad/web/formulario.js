window.dataLayer = window.dataLayer || [];
let enviado = false;
document.getElementById("contacto").addEventListener("submit", async (evento) => {
  evento.preventDefault();
  if (enviado) return;
  enviado = true;
  const respuesta = await fetch("/api/contacto", { method: "POST", body: new FormData(evento.target) });
  enviado = respuesta.ok;
  if (!respuesta.ok) return;
  document.getElementById("gracias").hidden = false;
  window.dataLayer.push({ event: "generate_lead" });
});
