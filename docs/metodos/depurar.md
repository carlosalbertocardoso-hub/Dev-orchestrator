# Depurar un fallo difícil

Traducido, resumido y adaptado a DVS de la skill [`diagnosing-bugs`](https://github.com/mattpocock/skills/blob/688f28b1fffc493a91d0d92f4a41ec1a8a853194/skills/engineering/diagnosing-bugs/SKILL.md), © 2026 Matt Pocock, [licencia MIT](licencias/mattpocock-skills.txt). Es una ayuda para trabajar, no un permiso: manda [AGENTS.md](../../AGENTS.md). No se ha medido si mejora los resultados de DVS.

## 1. Un comando que falle por este fallo

Es lo más importante. Antes de buscar la causa, tener **un solo comando ya ejecutado** que:

- recorra el código que falla y compruebe el síntoma exacto que se ha visto, no solo que «no da error»;
- dé siempre el mismo resultado;
- tarde segundos;
- no necesite a una persona.

Formas de conseguirlo, por este orden: una prueba que falle; el módulo con una entrada fija y su salida esperada; Chrome sin ventana sobre una página local; una respuesta guardada y repetida; muchas entradas al azar; `git bisect` si antes funcionaba; la misma entrada en la versión buena y en la mala.

Si el fallo va y viene, repetir el disparo muchas veces y estrechar los tiempos hasta que salga a menudo.

Si no se consigue, parar y decirlo, con lo que se ha probado y lo que falta. No seguir con suposiciones. Ocultar claves y datos personales antes de enseñar una salida.

## 2. Reproducir y reducir

Comprobar que es el mismo fallo que se avisó, no otro parecido. Quitar entradas, configuración y pasos de uno en uno, repitiendo el comando, hasta que todo lo que quede sea necesario para que falle.

## 3. Varias causas posibles

Escribir de tres a cinco, ordenadas, antes de probar ninguna. Cada una con lo que predice: «si la causa es X, al cambiar Y el fallo desaparece». Sin predicción no sirve.

## 4. Comprobarlas

Cambiar una sola cosa cada vez. Mejor mirar el valor en el punto dudoso que llenar el código de mensajes; los que se añadan llevan una marca única, por ejemplo `[DEBUG-a4f2]`, para quitarlos todos al final. Si el problema es de lentitud, medir primero.

## 5. Arreglar

1. Convertir el caso reducido en una prueba y **verla fallar** antes de tocar el código. Debe pasar por donde ocurre el fallo de verdad; si no hay forma, decirlo, porque eso también es un hallazgo.
2. Arreglar y verla pasar.
3. Repetir el comando del paso 1 con el caso original.

## 6. Cerrar

Quitar marcas y archivos de prueba, y escribir en la PR cuál era la causa. Tras dos rondas de corrección sin éxito, replantear el enfoque.
