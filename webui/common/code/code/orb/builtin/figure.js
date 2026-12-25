
import * as parserModule from "/code/code/orb/parse.js";
import { build, initialState } from "/code/code/orb/build.js";

export async function figure(node, state, args) {
    if (state.upper.figureCount === undefined) {
        state.upper.figureCount = 0;
    }

    state.upper.figureCount += 1;

    const figureSet = args[0];
    const figureName = args[1];

    const figure = $element("figure");
    const figCaption = $element("figcaption");

    const image = $element("img");
    image.src = `/media/${figureSet}/full/${figureName}.webp`;
    image.loading = "lazy";
    const preload = new Image();
    preload.src = image.src;
    await preload.decode();
    image.width = preload.naturalWidth;
    image.height = preload.naturalHeight;

    const linkAligner = $div("linkAligner");
    linkAligner.style.aspectRatio = `${image.width} / ${image.height}`;

    const fullSize = $element("a");
    fullSize.href = `/media/${figureSet}/full/${figureName}.webp`;
    fullSize.target = "_blank";
    fullSize.title = "Open full-size in new tab";
    fullSize.textContent = "↗";

    const captionContent = await build({
        ...state,
        nodes: node.content.nodes,
        domNodes: [],
        segment: null,
        upper: state.upper,
        wrapperType: null
    });
    figCaption.append(
        document.createTextNode(`Figure ${state.upper.figureCount}: `),
        ...captionContent.domNodes
    );

    state.domNodes.push(
        figure.$with(
            linkAligner.$with(
                image,
                fullSize
            ),
            figCaption
        )
    )
}

export async function multifigure(node, state, args) {
    console.log(node);
    console.log(state);
    console.log(args);

    if (state.upper.figureCount === undefined) {
        state.upper.figureCount = 0;
    }

    state.upper.figureCount += 1;

    const topLevelFigure = $element("figure", "multifigure toplevel");
    topLevelFigure.classList = "multifigure";
    topLevelFigure.id = $id(`figure_${state.upper.figureCount}`);

    const style = $element("style", "multifigure style");

    const carousel = $div("carousel", "multifigure thumbnails");

    const figures = [];
    const thumbnails = [];

    let innerCount = 0;

    for (const entry of node.content.nodes) {
        const args = state.args(entry).split("|").map(_ => _.trim());
        const content = state.content(entry);

        if (args.length !== 2) {
            console.warn("bad figure definition");
            console.log(node);
            console.log(args);
            continue;
        }

        innerCount += 1;

        const figureSet = args[0];
        const figureName = args[1];

        const figure = $element("figure");

        figure.id = $id(`figure_${state.upper.figureCount}_${innerCount}`);

        const figCaption = $element("figcaption");

        const image = $element("img");
        image.src = `/media/${figureSet}/full/${figureName}.webp`;
        image.loading = "lazy";
        const preload = new Image();
        preload.src = image.src;
        await preload.decode();
        image.width = preload.naturalWidth;
        image.height = preload.naturalHeight;

        const linkAligner = $div("linkAligner");
        linkAligner.style.aspectRatio = `${image.width} / ${image.height}`;

        const fullSize = $element("a");
        fullSize.href = `/media/${figureSet}/full/${figureName}.webp`;
        fullSize.target = "_blank";
        fullSize.title = "Open full-size in new tab";
        fullSize.textContent = "↗";

        const captionContent = await build({
            ...state,
            nodes: entry.content.nodes,
            domNodes: [],
            segment: null,
            upper: state.upper,
            wrapperType: null
        });
        figCaption.append(
            document.createTextNode(`Figure ${state.upper.figureCount}.${innerCount}: `),
            ...captionContent.domNodes
        );

        figures.push(figure.$with(
            linkAligner.$with(
                image,
                fullSize
            ),
            figCaption
        ));

        const thumb = $element("img");
        thumb.src = `/media/${figureSet}/thumb/${figureName}.avif`;
        thumb.loading = "lazy";
        thumb.draggable = false;

        const textualSelector = $div("selector");

        const radioName = `${topLevelFigure.id}_radio`;

        const radio = $element("input");
        radio.type = "radio";
        radio.name = radioName;
        radio.value = figure.id;
        radio.checked = innerCount === 1;

        const label = $element("label");
        thumbnails.push(
            label.$with(
                thumb,
                textualSelector.$with(
                    radio,
                    document.createTextNode(`Fig. ${state.upper.figureCount}.${innerCount}`)
                )
            )
        );

        style.textContent += `.multifigure:has(input[value="${figure.id}"]:checked) figure#${figure.id} {\n    display: block;\n}\n\n`;
    }


    state.domNodes.push(
        topLevelFigure.$with(
            style,
            ...figures,
            carousel.$with(...thumbnails)
        )
    )
}

