import {AbsoluteFill, Composition, interpolate, registerRoot, spring, useCurrentFrame, useVideoConfig} from 'remotion';

// An invented ten-second card with gradients, shadows and blur: the effects a GPU speeds up.
const STEPS = ['Medir', 'Probar', 'Decidir', 'Aprender'];

const Video = () => {
  const frame = useCurrentFrame();
  const {fps, durationInFrames} = useVideoConfig();
  const hue = interpolate(frame, [0, durationInFrames], [220, 290]);
  return (
    <AbsoluteFill style={{background: `linear-gradient(135deg, hsl(${hue},60%,12%), hsl(${hue + 40},70%,28%))`,
      fontFamily: 'sans-serif', color: 'white', alignItems: 'center', justifyContent: 'center'}}>
      {[0, 1, 2].map((n) => (
        <div key={n} style={{position: 'absolute', width: 420, height: 420, borderRadius: 210,
          background: `hsl(${hue + n * 60},80%,55%)`, filter: 'blur(90px)', opacity: 0.5,
          transform: `translate(${Math.sin(frame / 30 + n * 2) * 420}px, ${Math.cos(frame / 40 + n) * 220}px)`}} />
      ))}
      <div style={{fontSize: 90, fontWeight: 800, textShadow: '0 8px 30px rgba(0,0,0,.6)',
        transform: `scale(${spring({frame, fps})})`}}>DVS aprende solo</div>
      <div style={{display: 'flex', gap: 24, marginTop: 50}}>
        {STEPS.map((step, i) => (
          <div key={step} style={{fontSize: 40, padding: '18px 34px', borderRadius: 18,
            background: 'rgba(255,255,255,.14)', boxShadow: '0 10px 30px rgba(0,0,0,.4)',
            opacity: spring({frame: frame - 45 - i * 45, fps}),
            transform: `translateY(${(1 - spring({frame: frame - 45 - i * 45, fps})) * 60}px)`}}>{step}</div>
        ))}
      </div>
    </AbsoluteFill>
  );
};

registerRoot(() => (
  <Composition id="Example" component={Video} durationInFrames={300} fps={30} width={1280} height={720} />
));
