# Revisar una web antes de darla por buena

Selección traducida y adaptada a DVS de dos trabajos de terceros:

- **[V]** [Web Interface Guidelines](https://github.com/vercel-labs/web-interface-guidelines/blob/434b7f91364665f2f733b310ec54809bf8f37937/command.md), © 2025 Vercel Labs, [licencia MIT](licencias/vercel-web-interface-guidelines.txt).
- **[I]** [`craft-floor.md` de Impeccable](https://github.com/pbakaus/impeccable/blob/acb4cfe14470b1fdf51e855431af618d936b7db8/skill/reference/craft-floor.md), © 2025 Paul Bakaus, [licencia Apache 2.0](licencias/impeccable.txt). Modificado: traducido, abreviado y sin sus reglas de estilo más discutibles.

Los puntos marcados **[DVS]** son propios. Es una ayuda para trabajar, no un permiso: manda [AGENTS.md](../../AGENTS.md). Se mira sobre la página ya hecha, en móvil y en escritorio, y completa a los [controles automáticos](../calidad.md), que ya miden contraste, etiquetas, foco, formulario y velocidad. Los puntos de aquí los juzga quien revisa.

## Formularios

- Cada campo lleva `name`, el `autocomplete` que le toca y el `type` o `inputmode` correcto, para que el móvil abra el teclado adecuado. [V]
- Se puede pegar en todos los campos. [V]
- La casilla y su texto se pulsan como una sola cosa. [V]
- El botón sigue activo hasta que empieza el envío, y durante el envío se ve que está trabajando. [V]
- El error aparece junto a su campo, dice cómo arreglarlo y el foco va al primero. [V]
- Los mensajes que aparecen solos se anuncian con `aria-live="polite"`. [V]
- El mensaje de éxito sale solo si el servidor ha respondido bien. Si falla o se corta la conexión, se dice, se conserva lo escrito y se ofrece otra vía. [DVS]

## Contenido y diseño

- El texto real cabe en todos los tamaños: nada se corta, se sale ni queda debajo de un dibujo. [V] [I]
- Las líneas de lectura tienen entre 65 y 75 caracteres, y hay más espacio encima de un título que debajo. [I]
- Los botones dicen lo que hacen: «Pedir presupuesto», no «Continuar». [V] [I]
- Existen los estados de pasar por encima, desactivado, cargando, error y vacío. [I]
- Todo lo que pedía el encargo está y se encuentra en segundos. [I]
- Las cifras y afirmaciones salen de datos reales; lo que es un ejemplo se dice. [I]
- Evitar lo que parece de plantilla si nadie lo ha pedido: tarjetas idénticas de icono, título y texto, títulos con degradado, secciones numeradas sin motivo y emojis en lugar de iconos. [I]

## Movimiento, imágenes y móvil

- Con `prefers-reduced-motion` no hay animaciones, o son mínimas. [V]
- Lo que se mueve solo más de cinco segundos se puede parar. [V]
- Nunca `transition: all`. [V]
- Las imágenes llevan `width` y `height`; las de más abajo, `loading="lazy"`. [V]
- No se bloquea el zoom. [V]
- Una cabecera fija no tapa el elemento que tiene el foco. [V]
- Lo que se hace arrastrando también se puede hacer pulsando y con teclado. [V]
- Lo que borra algo pide confirmación o deja deshacer. [V]
