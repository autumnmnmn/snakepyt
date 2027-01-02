
import * as parserModule from "/code/code/orb/parse.js";
import * as buildModule from "/code/code/orb/build.js";

function printNodes(nodes, source, depth = 0) {
  const indent = '  '.repeat(depth)
  for (const node of nodes) {
    const sym = node.tag.symbol
    const s = node.content?.start
    const e = node.content?.end
    const text = (s != null && e != null) ? JSON.stringify(source.slice(s, e+1)) : null
    console.log(`${indent}[${sym}] content(${s}..${e})${text ? ': ' + text : ''}`)
    if (node.args?.start != null)
      console.log(`${indent}  args: ${JSON.stringify(source.slice(node.args.start, node.args.end + 1))}`)
    if (node.content?.nodes?.length)
      printNodes(node.content.nodes, source, depth + 1)
  }
}

export async function main(orb) {
    const parsed = await parserModule.parse(orb);

    //printNodes(parsed.nodes, parsed.source);

    const build = await buildModule.build(buildModule.initialState(parsed));

    // TODO really for async shit that's currently awaited so we can check that everything got placed that was expected... we should move "pendingFootnotes" to a "promises" member of the topmost build object and then await all resolved

    // also, figure-heavy orbs are pretty slow to load unbaked, due to preloading of images. this is only a dev-time concern but it's getting to be a significant one. need to preload to get aspect ratios but maybe we just cache those somehow. then there's issues w/ changing the images & getting a stale cache hit. blugh

    if (build.pendingFootnotes.length !== 0) {
        console.error("Unplaced footnotes!");
        console.log(build.pendingFootnotes);
    }

    return { dom: build.domNodes, replace: true };
}

