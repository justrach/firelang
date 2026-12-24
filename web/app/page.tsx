import { readFileSync } from 'node:fs';
import { ArrowRight, ArrowUp } from 'lucide-react';
import CopyGuide from './copy-guide';
import Examples from './examples';
import Navigation from './navigation';
import Scene from './scene';
import { origin, share } from './share';

const description = 'Fire is a programming language for AI agents, built to evolve with them. Explore checkable contracts and see how agents improve the compiler.';
export const metadata = {
  ...share({
    title: 'Fire | A programming language for AI agents', description,
    path: '/', image: '/share/fire.png',
    alt: 'Fire. A programming language for AI agents, built to evolve with them. A pixel volcano glows at night.',
  }),
  alternates: { canonical: '/', types: { 'text/markdown': '/skill.md' } },
};

const website = {
  '@context': 'https://schema.org', '@type': 'WebSite', name: 'Fire',
  alternateName: 'Firelang', url: origin, description, inLanguage: 'en',
  sameAs: 'https://github.com/justrach/firelang',
};

export default function Home() {
  const guide = readFileSync('public/skill.md', 'utf8');
  return <>
    <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(website) }} />
    <Navigation />
    <main>
      <section className="hero" id="overview" aria-labelledby="fire">
        <Scene />
        <div className="wrap headline">
          <h1 id="fire">Fire</h1>
          <p>A programming language for AI agents, built to evolve with them.</p>
          <div className="ctas">
            <a className="primary" href="#docs">Get started <ArrowRight size={18} /></a>
            <CopyGuide guide={guide} />
          </div>
        </div>
      </section>
      <Examples />
      <section className="band" id="docs">
        <div className="wrap split">
          <div className="intro">
            <span className="eyebrow">Documentation</span>
            <h2>Get started</h2>
            <p>Fire compiles to native executables for Linux, Windows and macOS. The compiled program runs without Python, JavaScript or Zig.</p>
            <p>Run these commands from a <a href="https://github.com/justrach/firelang"><u>Fire checkout</u></a>. On Windows, use <code>.\firec.cmd</code> instead of <code>./firec</code>.</p>
            <a className="text-link" href="/skill.md" type="text/markdown">Read the agent guide <ArrowRight size={16} /></a>
            <a className="text-link" href="/changelog">View release changelog <ArrowRight size={16} /></a>
          </div>
          <div className="instructions">
            <details open>
              <summary>Build and run native code</summary>
              <p>After compiler setup, check the ring function, build it, then run the executable directly.</p>
              <pre>{`./firec check examples/ring.fire\n./firec build examples/ring.fire -o ring\n./ring`}</pre>
              <p>On Windows, run <code>.\ring.exe</code>. The cursor advances to 7, then wraps to 0.</p>
            </details>
            <details>
              <summary>Start a project with Fire 0.0.3.12</summary>
              <p>With Fire on your PATH, use <code>ainit</code> to create a working main function, a proof test and an <code>AGENTS.md</code> guide. Use <code>init</code> to skip the guide.</p>
              <pre>{`fire doctor\nfire ainit hello\ncd hello\nfire rules\nfire lint --strict\nfire check --json\nfire test\nfire run\nfire build --release`}</pre>
              <p>Edit <code>src/main.fire</code>. The starter prints <code>the answer is 42</code>. Scalar linting requires Python 3.9+ and Z3. Release builds go in <code>target/release/</code>. All profiles check proofs.</p>
            </details>
            <details>
              <summary>Set up the compiler</summary>
              <p>The first native command builds the compiler from source. No Python required.</p>
              <p>On macOS, install Xcode Command Line Tools, pkg-config and Z3. On Debian or Ubuntu, install <code>build-essential libz3-dev</code>.</p>
              <p>On Windows, use PowerShell, Zig and a matching <code>libz3.dll</code> on PATH. Some Z3 builds also need the Visual C++ Redistributable.</p>
            </details>
            <details>
              <summary>Build for another operating system</summary>
              <p>Fire checks scalar programs and emits the machine code. Zig links it for <code>linux-x64</code>, <code>linux-arm64</code>, <code>windows-x64</code>, <code>windows-arm64</code>, <code>macos-x64</code> or <code>macos-arm64</code>. The Windows ARM64 build has not yet run on a Windows ARM64 device.</p>
              <pre>./firec build examples/ring.fire --target linux-x64 -o ring-linux</pre>
            </details>
            <details>
              <summary>Optional: run in a browser</summary>
              <p>This playground uses WebAssembly so you can try Fire without installing a compiler. For local Wasm export, install Python 3.9+ and the Z3 executable. Choose a fresh output name. Fire emits Wasm, a JavaScript module with the bytes embedded, and TypeScript declarations. Pass unsigned 64-bit values as bigints.</p>
              <pre>./firec wasm examples/ring.fire --ts -o demo.wasm</pre>
              <pre>{`import { next } from './demo.mjs';\nconsole.log(next(7n, 8n)); // 0n`}</pre>
            </details>
            <details>
              <summary>Understand the safety boundary</summary>
              <p>Fire checks obligations for supported functions. It is an experimental language, not a verified compiler or a sandbox. Only run trusted programs. A failed Wasm precondition traps at runtime.</p>
            </details>
          </div>
        </div>
      </section>
      <section id="renderer" className="wrap split">
        <div className="intro">
          <span className="eyebrow">Renderer</span>
          <h2>Behind the embers</h2>
          <p>Fire controls the clock, camera easing and the lifetime of every spark in the landscapes above. The same Wasm module drives both rendering paths.</p>
          <a className="text-link" href="#overview">Back to the scene <ArrowUp size={16} /></a>
        </div>
        <ol className="pipeline">
          <li><h3>Fire</h3><p>Bounds on time and brightness are checked before compilation.</p></li>
          <li><h3>WebAssembly</h3><p>Generated bindings let TypeScript sample those functions and fill the GPU buffers.</p></li>
          <li><h3>WebGPU</h3><p>Our renderer draws a heat effect over the landscape and adds the sparks in one instanced draw. Canvas 2D takes over without a GPU.</p></li>
        </ol>
      </section>
    </main>
    <footer><div className="wrap"><a className="brand" href="#overview"><img src="/icon.svg" width="21" height="24" alt="" />Fire</a><a className="text-link" href="/blog/manifesto">Read the manifesto <ArrowRight size={16} /></a></div></footer>
  </>;
}
