import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium", app_title="Classify ABC Books pages")


@app.cell(hide_code=True)
def intro(mo):
    mo.md(r"""
    # ABC Books: page images, tags, and image classification

    /// details | About this notebook
        type: info

    This is a [marimo](https://marimo.io) notebook that has been exported to HTML+WASM so it can run in the browser. All the code run here is run locally on your computer: nothing is sent to external servers. (This does mean model training will be faster or slower depending on your hardware, and maybe how many applications or tabs you have open...)

    This notebook is running in **edit** mode with the code blocks hidden by default. If you are interested in seeing how it is implemented, click into a collapsed block to view the code.

    Switch to **application view** using the ::lucide:layout-template:: button in the bottom right menu. Use the ::lucide:square-pen:: to switch back to **edit view**.

    ///

    ## [The ABC Books collection](https://commons.princeton.edu/abcbooks/about/)

    > ABC Books is a digital archive of historical alphabet books from the Cotsen Children’s Library at Princeton, designed specifically for the use of students in ENG 304: Children’s Literature.

    Many page images in the ABC Books collection have received **human-assigned tags** that describe the page content in some way, as for example [page 5 of *A B SEE*, here](https://commons.princeton.edu/abcbooks/leaf/a-b-see-by-lucille-ogle-and-tina-thoburn-illustrated-by-ralph-stobart-5/).

    This notebook explores using these tags to train a simple classification model that can predict whether or not a page image should have a given tag. If we train a model on existing tags, can it successfully suggest those same tags for pages that haven't been tagged yet?

    ## Outline

    In this notebook we will:

    1. load the prepared image and tag data,
    2. pick a tag and train a simple classifier that predicts whether a page has that tag,
    3. evaluate the classifier and look at the pages it gets right and wrong,
    4. run it on untagged pages and examine the results.

    ---

    ## 🟢 Press ▶️ in the bottom right to start the notebook!

    ---
    """)
    return


@app.cell(hide_code=True)
async def imports():
    import sys
    from enum import Enum, auto

    if sys.platform == "emscripten":
        # In the browser (WASM), install packages that aren't bundled with Pyodide
        import micropip

        # iconoscope v0.2.2 has relaxed dependencies for compatibility with pyodide
        # install base version of package without embed/analysis extras
        # install dependencies first and then install iconoscope without dependencies
        await micropip.install(["piffle", "iconoscope>=0.2.2"])

    from pathlib import Path

    import marimo as mo
    import polars as pl
    from iconoscope.dataset import ImageDataset
    from piffle.image import IIIFImageClient
    from sklearn.calibration import CalibratedClassifierCV
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score
    from sklearn.model_selection import GroupShuffleSplit, StratifiedGroupKFold
    from sklearn.neural_network import MLPClassifier
    from sklearn.svm import SVC

    return (
        CalibratedClassifierCV,
        Enum,
        GroupShuffleSplit,
        IIIFImageClient,
        ImageDataset,
        MLPClassifier,
        Path,
        RandomForestClassifier,
        SVC,
        StratifiedGroupKFold,
        accuracy_score,
        auto,
        mo,
        pl,
    )


@app.cell(hide_code=True)
async def paths(Path, mo):
    # Data files live in `public/data/` next to this notebook; in the browser (WASM)
    # this is a URL. Polars can read CSVs from a local path or URL directly.
    data_dir = mo.notebook_location() / "public" / "data"
    pages_file = str(data_dir / "pages.csv")
    tags_file = str(data_dir / "page_tags.csv")
    books_file = str(data_dir / "books.csv")

    # h5py needs a local file, so download the embeddings when running in WASM
    embeddings_file = data_dir / "abcbooks.h5"
    if not isinstance(data_dir, Path):
        from pyodide.http import pyfetch

        _resp = await pyfetch(str(embeddings_file))
        embeddings_file = Path("abcbooks.h5")
        embeddings_file.write_bytes(await _resp.bytes())
    return books_file, embeddings_file, pages_file, tags_file


@app.cell(hide_code=True)
def _(embeddings_df, mo, page_tags_df, untagged_df):
    # Calculate the counts using the height of the dataframes
    img_count = embeddings_df.height
    tagged_count = page_tags_df.height
    untagged_count = untagged_df.height

    mo.md(f"""
    ## Load the data

    The underlying code in this section loads both the image data (in the form of image embeddings: see below) and the tag data. Tags have been normalized by converting all tags to lowercase so that a tag of 'Hat' and a tag of 'hat' is treated as the same tag.

    There are {img_count:,} images in this dataset: {tagged_count:,} have at least one tag, and {untagged_count:,} have zero tags.

    ### Image embeddings: how do computers 'see'?

    To a computer, an image is a grid of colored pixels. It is helpful to first process each image to turn it into an "embedding": a long list of numbers that are meaningful to computers because images that are similar to each other will have similar embeddings.

    There are multiple ways to generate image embeddings. In this notebook, we are using two sets of image embeddings which have been precomputed to save on processing time. The models used to generate the embeddings are the following:

    - [**DINOv2**](https://ai.meta.com/blog/dino-v2-computer-vision-self-supervised-learning/): This model was trained to look at the visual structure of images (shapes, textures, objects) without needing text instructions.
    - [**SigLIP**](https://huggingface.co/docs/transformers/model_doc/siglip): This model was trained to understand the relationship between images and language. It is specifically designed to align visual features with human words.
    """)
    return


@app.cell(hide_code=True)
def model_select_control(ImageDataset, embeddings_file, mo):
    img_dataset = ImageDataset(embeddings_file)
    # embedding configurations (model + preprocessing) stored in the dataset
    embedding_configs = img_dataset.configs_by_label()
    _model_names = {"dinov2": "DINOv2", "siglip": "SigLIP"}

    def _display_name(config):
        """Friendly model name, plus any non-default preprocessing options."""
        _name = _model_names.get(config.model.name, config.model.name)
        if config.option_labels:
            _name += f" ({', '.join(config.option_labels)})"
        return _name

    # dropdown value is the display name; look up the config by display name
    embedding_configs = {
        _display_name(_config): _config for _config in embedding_configs.values()
    }
    model_select = mo.ui.dropdown(
        options=list(embedding_configs),
        value=next(iter(embedding_configs)),
        label="Embedding model",
    )
    # displayed with the other training controls below
    return embedding_configs, img_dataset, model_select


@app.cell(hide_code=True)
def load_h5(embedding_configs, img_dataset, mo, pl):
    # Keep all model features alongside shared image metadata.
    feature_columns = {_label: f"features_{_label}" for _label in embedding_configs}
    embeddings_df = img_dataset.load_data().with_columns(
        canvas_id=pl.col.image_path.str.split("/")
        .list.last()
        .str.replace(r"\.jpg$", "")
    )
    for _label, _config in embedding_configs.items():
        _features = img_dataset.load_data(features=True, paths=False, config=_config)
        embeddings_df = embeddings_df.with_columns(
            _features["features"].alias(feature_columns[_label])
        )
    mo.md(
        f"The notebook has loaded embeddings for **{embeddings_df.height:,} images** generated by **{'** and **'.join(embedding_configs)}**."
    )
    return embeddings_df, feature_columns


@app.cell(hide_code=True)
def load_meta(IIIFImageClient, books_file, pages_file, pl, tags_file):
    # IIIF image API endpoint for Princeton (Figgy) images
    iiif_image_api = "https://iiif-cloud.princeton.edu/iiif/2"
    # includes canvas_id, page label, and IIIF image_id from prep_data.py;
    # add book title from books file
    pages_df = (
        pl.read_csv(pages_file, schema_overrides={"label": pl.String}).join(
            pl.read_csv(books_file).select(
                "book_id",
                # drop subtitle (after colon) from long titles
                title=pl.when(
                    (pl.col.title.str.len_chars() > 50) & pl.col.title.str.contains(":")
                )
                .then(pl.col.title.str.split(":").list.first().str.strip_chars())
                .otherwise(pl.col.title),
            ),
            on="book_id",
            how="left",
        )
    ).with_columns(
        thumbnail=pl.col.image_id.map_elements(
            lambda img_id: str(IIIFImageClient(iiif_image_api, img_id).size(width=500)),
            return_dtype=pl.String,
        ),
    )
    tags_df = pl.read_csv(tags_file)  # already normalized in prep_data.py
    return pages_df, tags_df


@app.cell(hide_code=True)
def _(embeddings_df, feature_columns, pages_df, pl, tags_df):
    # Image paths and page labels do not depend on the embedding model.
    image_metadata_df = embeddings_df.drop(list(feature_columns.values()))
    # one row per image: embedding row, book, page, and its list of tags
    # (null tags = page has not been tagged)
    page_metadata_df = (
        image_metadata_df.join(pages_df, on="canvas_id", how="inner")
        .join(
            tags_df.group_by("page_id").agg(tags=pl.col.tag),
            on="page_id",
            how="left",
        )
        .with_columns(is_tagged=pl.col.tags.is_not_null())
        .sort("canvas_id")
    )

    tagged_metadata_df = page_metadata_df.filter(pl.col.is_tagged)
    return page_metadata_df, tagged_metadata_df


@app.cell(hide_code=True)
def join(embeddings_df, feature_columns, page_metadata_df, pl):
    # Attach all model features; changing models does not rebuild these tables.
    all_pages_df = page_metadata_df.join(
        embeddings_df.select("canvas_id", *feature_columns.values()),
        on="canvas_id",
        how="left",
        validate="1:1",
    ).sort("canvas_id")
    page_tags_df = all_pages_df.filter(pl.col.is_tagged)
    untagged_df = all_pages_df.filter(~pl.col.is_tagged)
    return page_tags_df, untagged_df


@app.cell(hide_code=True)
def _(mo):
    mo.md(r"""
    ### Most common tags

    A tag needs enough examples for the computer to learn from it. Further, a tag should have examples from *multiple books*. Otherwise, if all of the examples of a tag come from the same book, there is a risk that the model simply learns the visual style of the *book* rather than the visual indications of the specific *tag*.

    The below table lists the most common tags in the ABC Books corpus. Try clicking on the 'view tagged pages' link in the 'ABC Books link' column to pull up all pages with that that tag anywhere in the course website!
    """)
    return


@app.cell(hide_code=True)
def tag_counts(mo, pl, tagged_metadata_df):
    tag_counts = (
        tagged_metadata_df.explode("tags")
        .group_by(tag="tags")
        .agg(pages=pl.len(), books=pl.col.book_id.n_unique())
        .with_columns(
            link=pl.col.tag.map_elements(
                # create html link to view pages with this tag on ABC Books class site
                lambda tag: mo.Html(
                    f"<a href='https://commons.princeton.edu/abcbooks/tag/?tag={tag}' target='_blank'>view tagged pages</a>"
                )
            )
        )
        .sort("pages", descending=True)
    )

    # update dataframe columns names to make them more readable / informative; for this table only
    display_labels = {
        "tag": "Tag",
        "pages": "Number of Pages",
        "books": "Number of Books",
        "link": "ABC Books link",
    }

    mo.ui.table(
        data=tag_counts.head(30).rename(display_labels),
        selection=None,
        label="Most common tags",
    )
    return (tag_counts,)


@app.cell(hide_code=True)
def pick_md(mo):
    mo.md(r"""
    ---

    ## Train a classifier

    This notebook is set up to explore using three different possible **classifiers** to judge whether or not a page should have a given tag or tags. These classifiers are:

    <!-- To do: more undergrad-friendly descriptors for each classier here -->

    * **Random forest**: many decision trees, each voting on the answer. It is an approach that tends to be more robust: the majority vote means it is less likely to be thrown off by outlier data points.
    * **Support vector machine (SVM)**: finds a smooth, curved boundary between pages with and without the tag. It is an approach that works well at finding the tipping point between two categories, but it might be thrown off by outlier data points.
    * **Neural network (MLP)**: a small network with one hidden layer of 256 units. It is an approach that is effective at finding complex non-linear relationships within data, but it is difficult to get *explainable* results about the decisions made by the model.

    ---

    ## 🟢 Test it out!

    ---

    Choose one or more tags, a classifier, and an embedding model, then click **Train classifier**.
    For example, select both `animal` and `animals` to treat either tag as a match.

    /// details | Technical notes...

    Every tagged page is labeled **1** if it
    has **any** selected tag and **0** otherwise, and we fit the classifier on the embeddings.
    Tagged pages **without** the selected tag(s) are the **negative examples**. By default
    all of them are used (100%). Lowering **% negative examples to include** keeps only that
    share of them, randomly sampled within each book so both sets
    keep a mix of books.

    ///
    """)
    return


@app.cell(hide_code=True)
def controls(Enum, auto, mo, pl, tag_counts):
    # Label each tag with its page count; selected values are the tags themselves.
    _options = {
        f"{_r['tag']} ({_r['pages']} pages)": _r["tag"]
        for _r in tag_counts.filter(pl.col.pages >= 30, pl.col.books >= 4).iter_rows(
            named=True
        )
    }
    tag_select = mo.ui.multiselect(
        options=_options,
        value=[],
        label="Tags (match any)",
    )

    class Classifier(Enum):
        RANDOMFOREST = auto()
        SVM = auto()
        MLP = auto()

    # classifier labels

    classifier_labels = {
        Classifier.RANDOMFOREST: "Random forest",
        Classifier.SVM: "Support vector machine",
        Classifier.MLP: "Neural network",
    }

    # abbreviations for classifiers that have them
    classifier_abbrevs = {Classifier.SVM: "SVM", Classifier.MLP: "MLP"}

    classifier_options = {}
    for opt in Classifier:
        # get abbreviation if there is one
        abbrev = classifier_abbrevs.get(opt)
        # if an abbreviation is set, add in parentheses
        abbrev = f" ({abbrev})" if abbrev else ""
        label = f"{classifier_labels[opt]}{abbrev}"
        classifier_options[label] = opt

    def classifier_shorthand(value):
        # use abbreviation if there is one, otherwise full name
        return classifier_abbrevs.get(value) or classifier_labels[value]

    classifier_select = mo.ui.dropdown(
        options=classifier_options,
        value=classifier_labels[Classifier.RANDOMFOREST],
        label="Classifier",
    )
    negative_sample_size = mo.ui.slider(
        10,
        100,
        step=5,
        value=100,
        label="% negative examples to include",
        show_value=True,
    )
    # fraction of books held out for testing
    test_size = 0.2
    # displayed together with the train button in the next cell
    return (
        Classifier,
        classifier_select,
        classifier_shorthand,
        negative_sample_size,
        tag_select,
        test_size,
    )


@app.cell(hide_code=True)
def tag_flags_df(pl, tag_select, tagged_metadata_df):
    # Row position, book, and whether each tagged page has any selected tag.
    # Row order matches page_tags_df (both sorted by canvas_id), so row
    # positions are valid indices into it.
    tag_flags_df = tagged_metadata_df.select(
        pl.arange(0, tagged_metadata_df.height).alias("idx"),
        "book_id",
        tagged=pl.col("tags")
        .list.set_intersection(sorted(tag_select.value))
        .list.len()
        .gt(0),
    )
    return (tag_flags_df,)


@app.cell(hide_code=True)
def sampling_helpers(GroupShuffleSplit, pl):
    def sample_negatives(tag_flags_df, negative_sample_size):
        """Selected-tag positives plus a book-stratified sample of the rest.

        Every book keeps the same share of its negatives (at least one), so
        the sampled pool spans the same books as the full tagged set. Shared
        by the control preview and the train cell so both match.
        """
        _positives = tag_flags_df.filter(pl.col("tagged")).get_column("idx")
        _share = negative_sample_size.value / 100
        _negatives = (
            tag_flags_df.filter(~pl.col("tagged"))
            .group_by("book_id")
            .map_groups(
                lambda _book: _book.sample(
                    n=max(1, round(_book.height * _share)),  # at least one per book
                    seed=0,
                )
            )
            .get_column("idx")
        )
        return pl.concat([_positives, _negatives]).sort().to_numpy()

    def preview_split(pooled_idx, tag_flags_df, test_size):
        """Approximate train/test sizes for the preview, reusing the sampling."""
        _book_groups = tag_flags_df.join(
            pl.DataFrame({"idx": pooled_idx}), on="idx", how="semi"
        ).get_column("book_id")
        _split = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=0)
        _train, _ = next(_split.split(_book_groups, groups=_book_groups))
        return len(_train), len(_book_groups) - len(_train)

    return preview_split, sample_negatives


@app.cell(hide_code=True)
def train_button_control(
    classifier_select,
    mo,
    model_select,
    negative_sample_size,
    preview_split,
    sample_negatives,
    tag_flags_df,
    tag_select,
    test_size,
):
    # separate cell so the button is re-created (and enabled) when a tag is chosen;
    # all training controls are displayed here as one block
    train_button = mo.ui.run_button(
        label="Train classifier",
        kind="success",
        disabled=not tag_select.value,
        tooltip="Choose at least one tag first" if not tag_select.value else None,
    )
    # Page counts preview the sampled pool and its book split.
    if tag_select.value:
        _tagged_count = int(tag_flags_df["tagged"].sum())
        _pooled_idx = sample_negatives(tag_flags_df, negative_sample_size)
        _train_count, _test_count = preview_split(_pooled_idx, tag_flags_df, test_size)
        _tag_report = (
            f"Your dataset currently includes "
            f"**{_tagged_count:,}** pages with the selected {'tag' if len(tag_select.value) == 1 else 'tags'} and "
            f"**{len(_pooled_idx) - _tagged_count:,}** tagged pages without the selected {'tag' if len(tag_select.value) == 1 else 'tags'}."
        )
    else:
        _tag_report = ""
    mo.vstack(
        [
            mo.hstack(
                [
                    tag_select,
                    classifier_select,
                    model_select,
                ],
                justify="start",
                wrap=True,
            ),
            negative_sample_size,
            mo.md(f"_{_tag_report}_")
            if _tag_report
            else mo.md("_Select at least one tag to get started!_"),
            train_button,
        ]
    )
    return (train_button,)


@app.cell(hide_code=True)
def run_history(mo):
    # accuracy of recent training runs, for comparison across tags and classifiers
    get_run_history, set_run_history = mo.state([])
    return get_run_history, set_run_history


@app.cell(hide_code=True)
def train(
    CalibratedClassifierCV,
    Classifier,
    GroupShuffleSplit,
    MLPClassifier,
    RandomForestClassifier,
    SVC,
    StratifiedGroupKFold,
    accuracy_score,
    classifier_select,
    classifier_shorthand,
    feature_columns,
    mo,
    model_select,
    negative_sample_size,
    page_tags_df,
    sample_negatives,
    set_run_history,
    tag_flags_df,
    tag_select,
    test_size,
    train_button,
):
    mo.stop(
        not tag_select.value or not train_button.value,
    )
    # Keep a single display label for this combined binary classification task.
    # Sorting makes the history label independent of selection order.
    _selected_tags = sorted(tag_select.value)
    target_tag = " or ".join(_selected_tags)
    y = (
        page_tags_df["tags"]
        .list.set_intersection(_selected_tags)
        .list.len()
        .gt(0)
        .to_numpy()
        .astype(int)
    )
    X = page_tags_df[feature_columns[model_select.value]].to_numpy()
    groups = page_tags_df["book_id"].to_numpy()

    # Keep all positives, but only a share of the negatives, sampled within
    # each book; sample the full pool so the test set matches the training mix.
    _pool_idx = sample_negatives(tag_flags_df, negative_sample_size)

    # Split the sampled pool by book, never placing one book in both sets.
    _pool_groups = groups[_pool_idx]
    _split = GroupShuffleSplit(n_splits=1, test_size=test_size, random_state=0)
    train_idx, test_idx = next(_split.split(_pool_groups, groups=_pool_groups))
    # Map positions within the pool back to page_tags_df rows.
    train_idx, test_idx = _pool_idx[train_idx], _pool_idx[test_idx]

    _train_positive = int(y[train_idx].sum())
    _test_positive = int(y[test_idx].sum())
    _train_negative = len(train_idx) - _train_positive
    _test_negative = len(test_idx) - _test_positive
    _pool_negative = len(_pool_idx) - _train_positive - _test_positive
    _train_tag_books = len(set(groups[train_idx][y[train_idx] == 1]))
    _test_tag_books = len(set(groups[test_idx][y[test_idx] == 1]))
    _split_summary = mo.ui.table(
        [
            {
                "Set": "Train",
                "Books": len(set(groups[train_idx])),
                "Pages": len(train_idx),
                "Pages with tag": _train_positive,
                "Pages without tag": _train_negative,
                # "Excluded by sampling": _pool_negative
                # - _train_negative
                # - _test_negative,
                # "Books with tag": _train_tag_books,
            },
            {
                "Set": "Test (unseen books)",
                "Books": len(set(groups[test_idx])),
                "Pages": len(test_idx),
                "Pages with tag": _test_positive,
                "Pages without tag": _test_negative,
                # "Excluded by sampling": 0,
                # "Books with tag": _test_tag_books,
            },
        ],
        label=f"Recorded tag: {target_tag}",
        selection=None,
        pagination=False,
        show_download=False,
        show_data_types=False,
    )
    _warnings = []
    if _test_positive == 0:
        _warnings.append(
            f"None of the test pages have a recorded `{target_tag}` tag. "
            "Always guessing ‘no’ would score 100% accuracy, so this test cannot tell us "
            "whether the classifier finds the tag."
        )
    elif _test_negative == 0:
        _warnings.append(
            f"All test pages have a recorded `{target_tag}` tag. "
            "Always guessing ‘yes’ would score 100% accuracy, so this test cannot tell us "
            "whether the classifier avoids incorrect suggestions."
        )
    elif _test_tag_books == 1:
        _warnings.append(
            f"All test examples tagged `{target_tag}` come from just one book. "
            "The results may reflect that book’s particular style rather than performance across books."
        )
    if _train_tag_books == 1:
        _warnings.append(
            f"All training examples tagged `{target_tag}` come from just one book. "
            "The classifier may learn that book’s style rather than the tag’s content."
        )
    _split_report = mo.vstack(
        [_split_summary]
        + [
            mo.callout(
                mo.md(_warning + " Try another tag, or change the negative sampling."),
                kind="warn",
            )
            for _warning in _warnings
        ]
    )
    mo.stop(
        _train_positive == 0 or _train_negative == 0,
        mo.vstack(
            [
                _split_report,
                mo.callout(
                    "Training needs pages both with and without the recorded tag. "
                    "Try another tag, or change the negative sampling.",
                    kind="warn",
                ),
            ]
        ),
    )

    if classifier_select.value == Classifier.SVM:
        # Indices are relative to the outer training partition passed to fit.
        # Never use outer test books to fit the SVM or calibrate its scores.
        _calibration_splits = None
        _training_y = y[train_idx]
        _training_groups = groups[train_idx]
        _negative_books = len(set(_training_groups[_training_y == 0]))
        _max_folds = min(5, _train_tag_books, _negative_books)
        for _n_folds in range(_max_folds, 1, -1):
            _cv = StratifiedGroupKFold(n_splits=_n_folds, shuffle=True, random_state=0)
            _folds = list(_cv.split(X[train_idx], _training_y, groups=_training_groups))
            # Stratification is approximate: check both classes in every fold.
            if all(
                len(set(_training_y[_fit_idx])) == 2
                and len(set(_training_y[_cal_idx])) == 2
                for _fit_idx, _cal_idx in _folds
            ):
                _calibration_splits = _folds
                break
        mo.stop(
            _calibration_splits is None,
            mo.vstack(
                [
                    _split_report,
                    mo.callout(
                        "The SVM needs examples with and without the recorded tag "
                        "spread across enough training books to estimate its scores "
                        "on separate books. Try another tag "
                        "or choose a different classifier.",
                        kind="warn",
                    ),
                ]
            ),
        )
        # Each training page receives an out-of-fold score from an SVM that
        # has not seen its book; the final SVM is then fitted on all training pages.
        model = CalibratedClassifierCV(
            SVC(kernel="rbf"),
            cv=_calibration_splits,
            ensemble=False,
        )
    elif classifier_select.value == Classifier.MLP:
        # MLPClassifier has no class_weight option
        model = MLPClassifier(hidden_layer_sizes=(256,), max_iter=300, random_state=0)
    else:
        model = RandomForestClassifier(
            n_estimators=500,
            min_samples_leaf=2,
            random_state=0,
        )
    with mo.status.spinner(
        title=f"Training {classifier_shorthand(classifier_select.value)} for '{target_tag}'..."
    ):
        model.fit(X[train_idx], y[train_idx])
    probs = model.predict_proba(X[test_idx])[:, 1]
    preds = (probs >= 0.5).astype(int)
    accuracy = accuracy_score(y[test_idx], preds)
    # accuracy of always guessing "no tag"
    baseline_accuracy = 1 - y[test_idx].mean()

    def _add_run(_runs):
        """Append every completed run, keeping the last 10."""
        return (
            _runs
            + [
                {
                    "embedding": model_select.value,
                    "tag": target_tag,
                    "classifier": classifier_shorthand(classifier_select.value),
                    "negative_sample": negative_sample_size.value / 100,
                    "accuracy": float(accuracy),
                    "baseline": float(baseline_accuracy),
                }
            ]
        )[-10:]

    set_run_history(_add_run)

    _split_report
    return (
        accuracy,
        baseline_accuracy,
        model,
        preds,
        probs,
        target_tag,
        test_idx,
        y,
    )


@app.cell(hide_code=True)
def eval_md(mo):
    mo.md(r"""
    ---

    ## Reported results

    When training the model, the data was split into a **train** subset and a **test** subset.
    The trained model was automatically run on the **test** subset and accuracy scores have been generated from this run.

    **Accuracy** is the share of test pages the model labeled correctly, according to the data.
    Since individual tags are rare, we might compare the model's reported accuracy to the **baseline** score we get if we simply always guess that a page does *not* have the tag (e.g. "not hat").
    This comparison is useful because for rare tags this baseline score might already be high, so a model could have a high reported accuracy score but have not actually learned anything!

    /// details | Technical notes...

    Note that if negative sampling is used, it happens before splitting,
    so the test set has fewer negatives too -- this means the accuracy score is
    calculated on a smaller set of data as well.

    Also note that we split train/test
    **by book**, not by page: pages from the same book share a style,
    so testing on a book the model has seen would make it look better than it really is.
    ///
    """)
    return


@app.cell(hide_code=True)
def evaluate(
    accuracy,
    baseline_accuracy,
    classifier_select,
    classifier_shorthand,
    get_run_history,
    mo,
    model_select,
    preds,
    target_tag,
    test_idx,
    y,
):
    _runs = get_run_history()
    # Compare against the immediately preceding run regardless of settings for now.
    # Change this condition to require matching tag, embedding, and negative_sample
    # between _runs[-1] and _runs[-2] if only comparable runs should show an arrow.
    _compare_previous = len(_runs) > 1
    _previous = _runs[-2]["accuracy"] if _compare_previous else None
    _actual = y[test_idx]
    _found = int(((preds == 1) & (_actual == 1)).sum())
    _tagged = int((_actual == 1).sum())
    _extra = int(((preds == 1) & (_actual == 0)).sum())
    _suggested = int((preds == 1).sum())
    recall = int(((preds == 1) & (y[test_idx] == 1)).sum()) / int(
        (y[test_idx] == 1).sum()
    )
    precision = int(((preds == 1) & (y[test_idx] == 1)).sum()) / int((preds == 1).sum())
    f1 = 2 * (precision * recall) / (precision + recall)
    _counts = mo.md(
        (
            f"- Found **{_found:,} of {_tagged:,}** test pages tagged `{target_tag}`."
            if _tagged
            else f"- There are **no test pages tagged** `{target_tag}` to find."
        )
        + f"\n- Suggested `{target_tag}` for **{_extra:,} other test pages** without that recorded tag."
        + f"\n- Suggested `{target_tag}` for **{_suggested:,} test pages total**."
        + f"""\n/// details | ❗ Note...

    A suggestion without a recorded tag could be a bad prediction by the model, or it could be a page where that tag would be appropriate but no one has added it yet.

    ///

    /// details | ❓ How do these numbers relate to "precision", "recall", etc?

    **Precision** and **recall** are common metrics used in classification tasks.

    **Precision** looks at all of the results returned by the model as positive matches and tells you how many of those returned results are actually relevant matches. So, here, **precision** is the fraction of pages suggested by the model to have the given tag(s) that actually *are* tagged as such in the dataset. The current model achieved a **precision of {round(precision, 2)}**.

    **Recall**, conversely, looks at all of the data that is a relevant match and tells you how many of those relevant matches the model successfully returned as a positive match. So, here, **recall** is the fraction of how many pages containing the given tag(s) were actually correctly identified by the model. The current model achieved a **recall of {round(recall, 2)}**.

    The **F1 score** is often used in combination with precision and recall: it is the harmonic mean of the two metrics. Effectively, this means it is only possible to achieve a high F1 score (i.e., a score close to 1) if *both* precision and recall are also high. The current model achieved a **F1 score of {round(f1, 2)}**.
    ///"""
    )

    _stats = mo.hstack(
        [
            mo.stat(
                f"{accuracy:.1%}",
                label="Accuracy of the Trained Model:",
                caption=f"{model_select.value} · "
                + classifier_shorthand(classifier_select.value)
                + (f" (prev. {_previous:.1%})" if _previous is not None else ""),
                direction=None
                if _previous is None or accuracy == _previous
                else ("increase" if accuracy > _previous else "decrease"),
                bordered=True,
            ),
            mo.stat(
                f"{baseline_accuracy:.1%}",
                label="Compare a Baseline:",
                caption="if we always guess 'tag is not present'",
                bordered=True,
            ),
            mo.stat(
                f"{(accuracy - baseline_accuracy) * 100:+.1f} pts",
                label="Gain over Baseline:",
                caption="from baseline",
                direction="increase" if accuracy > baseline_accuracy else "decrease",
                bordered=True,
            ),
        ],
        justify="start",
    )
    mo.vstack([_stats, _counts], justify="start", align="start")
    return


@app.cell(hide_code=True)
def run_history_table(get_run_history, mo, pl):
    _runs = get_run_history()
    mo.vstack(
        [
            mo.md("""### Recent runs
            The table keeps your last 10 training runs so you can compare tags and classifiers.
            For a fair comparison of classifiers, keep the tag, embedding model, and negative
            sampling the same.
            Note: a higher reported accuracy on a different tag does not necessarily mean a better classifier!
            """),
            # history stores fractions; display percentages to match the stats
            pl.DataFrame(list(reversed(_runs)))[
                ["embedding", "tag", "classifier", "negative_sample", "accuracy"]
            ]
            # .with_columns(gain=(pl.col.accuracy - pl.col.baseline) * 100)
            .with_columns(
                pl.format(
                    "{}%", (pl.col("negative_sample") * 100).round(0).cast(pl.Int64)
                ),
                pl.format("{}%", (pl.col("accuracy") * 100).round(1)),
                # pl.when(pl.col.gain >= 0)
                # .then(pl.format("+{} pts", pl.col.gain.round(1)))
                # .otherwise(pl.format("{} pts", pl.col.gain.round(1))),
            )
            if _runs
            else mo.md("_No runs yet._"),
        ]
    )
    return


@app.cell(hide_code=True)
def examples_md(mo):
    mo.md(r"""
    ---

    ## Review the results

    Numbers only tell part of the story. Which pages does the model think are most likely
    to have the tag? Are the "mistakes" really mistakes, or missing tags?
    """)
    return


@app.cell(hide_code=True)
def thumb_size_control(mo):
    thumb_size = mo.ui.slider(
        100,
        500,
        step=25,
        value=200,
        label="",
        show_value=True,
        full_width=True,
    )
    mo.sidebar(
        mo.vstack(
            [mo.md("### Gallery controls"), mo.md("Thumbnail size (px)"), thumb_size]
        ).style({"width": "100%", "min-width": "0", "overflow": "hidden"}),
        width="220px",
    )
    return (thumb_size,)


@app.cell(hide_code=True)
def gallery_fn(mo, thumb_size):
    _gallery_css = """
    <style>
    .abc-gallery { display:flex; flex-wrap:wrap; gap:12px; position:relative; }
    .abc-item { flex:none; position:relative; }
    .abc-thumb { display:block; width:100%; border-radius:4px; }
    .abc-bar { height:6px; background:#e5e7eb; border-radius:3px; overflow:hidden; margin-top:4px; }
    .abc-bar > div { height:100%; }
    .abc-caption { font-size:0.8em; line-height:1.3; margin-top:2px; }
    </style>
    """

    def _prob_color(p):
        """Red (weak) -> amber -> green (strong)."""
        if p >= 0.75:
            return "#16a34a"
        if p >= 0.5:
            return "#84cc16"
        if p >= 0.25:
            return "#f59e0b"
        return "#ef4444"

    def gallery(df, title):
        """Thumbnails with title and predicted probability for each page.

        The bar shows prediction strength.
        """
        _w = thumb_size.value
        _items = []
        for r in df.iter_rows(named=True):
            _p = r["probability"]
            _items.append(
                f'<div class="abc-item" style="width:{_w}px">'
                f'<img class="abc-thumb" src="{r["thumbnail"]}" loading="lazy">'
                f'<div class="abc-bar" title="p={_p:.2f}"><div style="width:{_p * 100:.0f}%;background:{_prob_color(_p)}"></div></div>'
                f'<div class="abc-caption">{r["title"]}<br>{r["label"] or ""}<br><b>p={_p:.2f}</b></div>'
                "</div>"
            )
        _body = "".join(_items) if _items else "<em>No pages to show.</em>"
        return mo.vstack(
            [
                *([mo.md(f"### {title}")] if title else []),
                mo.Html(_gallery_css + f'<div class="abc-gallery">{_body}</div>'),
            ]
        )

    return (gallery,)


@app.cell(hide_code=True)
def _(gallery, mo, results_df, target_tag):
    mo.vstack(
        [
            mo.md("## Most confident"),
            mo.md(
                f"12 pages with the highest predicted probability of **{target_tag}** (cutoff of p ≥ 0.5)."
            ),
            gallery(
                results_df.sort("probability", descending=True).head(12),
                "",
            ),
        ]
    )
    return


@app.cell(hide_code=True)
def examples(
    gallery,
    mo,
    page_tags_df,
    pl,
    preds,
    probs,
    tag_select,
    target_tag,
    test_idx,
    y,
):
    results_df = page_tags_df[test_idx].with_columns(
        probability=pl.Series(probs),
        actual=pl.Series(y[test_idx]),
        predicted=pl.Series(preds),
    )

    mo.ui.tabs(
        {
            "True positives": gallery(
                results_df.filter((pl.col.predicted == 1) & (pl.col.actual == 1))
                .sort("probability", descending=True)
                .head(12),
                f"The model predicted the page was tagged with **{target_tag}**, and the page did have {'that tag' if len(tag_select.value) == 1 else 'those tags'}",
            ),
            "False positives": gallery(
                results_df.filter((pl.col.predicted == 1) & (pl.col.actual == 0))
                .sort("probability", descending=True)
                .head(12),
                f"The model predicted the page was tagged with **{target_tag}**, but the page did *not* have {'that tag' if len(tag_select.value) == 1 else 'those tags'}",
            ),
            "False negatives": gallery(
                results_df.filter((pl.col.predicted == 0) & (pl.col.actual == 1))
                .sort("probability")
                .head(12),
                f"The model predicted the page was *not* tagged with **{target_tag}**, but the page *did* have {'that tag' if len(tag_select.value) == 1 else 'those tags'}",
            ),
        }
    )
    return (results_df,)


@app.cell(hide_code=True)
def predict_md(mo, target_tag):
    mo.md(f"""
    ---

    ## Suggest tags for untagged pages

    Pages that do not have any tags were left out of training and evaluation.

    Now we can use the trained model to suggest which of them should be tagged as **{target_tag}**.
    """)
    return


@app.cell(hide_code=True)
def predict_untagged(
    feature_columns,
    gallery,
    mo,
    model,
    model_select,
    pl,
    target_tag,
    untagged_df,
):
    if untagged_df.is_empty():
        _out = mo.md("All pages with metadata are tagged; nothing to predict.")
    else:
        untagged_preds_df = untagged_df.with_columns(
            probability=pl.Series(
                model.predict_proba(
                    untagged_df[feature_columns[model_select.value]].to_numpy()
                )[:, 1]
            )
        ).sort("probability", descending=True)
        _n_flagged = (untagged_preds_df["probability"] >= 0.5).sum()
        # skip pages the model is essentially certain do NOT have the tag (p rounds to 0.00)
        _candidates = untagged_preds_df.filter(pl.col.probability >= 0.005)
        _out = mo.vstack(
            [
                mo.md(
                    f"The model suggests `{target_tag}` for **{_n_flagged:,}** of "
                    f"{untagged_df.height:,} untagged pages (p ≥ 0.5). "
                    f"{_candidates.height:,} pages have a non-zero probability. "
                    "The colored bar shows prediction strength."
                ),
                gallery(
                    _candidates.head(12),
                    f"Top 12 untagged pages most likely to show '{target_tag}'",
                ),
            ]
        )
    _out
    return


@app.cell(hide_code=True)
def exercises(mo):
    mo.md(r"""
    ---

    ## 🟢 ِExperiment!

    1. Try several tags. Which are easy to learn (`flag`? `bird`?) and which are hard (`rhyme`?)? Why might a *visual* model struggle with some tags?
    2. Train with the default of 100% negative examples, then lower the percent and retrain. Negative sampling happens before the train/test split, so the test set changes too. What happens to accuracy and the number of tagged pages found for a rare tag? Is it doing better than the baseline?
    3. Train the same tag with each classifier. Use the recent-runs table: which has the best accuracy? Do they make the same mistakes?
    4. Look at the false positives: are some of them pages that *should* have been tagged?

    ---
    """)
    return


@app.cell(hide_code=True)
def _(books_file, mo, pl):
    # display table of books included in this dataset
    def dpul_link(pul_id: str) -> str:
        return mo.Html(
            f"<a href='https://dpul.princeton.edu/cotsen/catalog/{pul_id}' target='_blank'>View on DPUL</a>"
        )

    # when running on locally, use a relative path
    img_base_path = "/public/assets/rights/"
    # when running on web assembly, use the base url for the notebook
    notebook_location = str(mo.notebook_location())
    if notebook_location.startswith("http"):
        img_base_path = f"{notebook_location}{img_base_path}"

    def license(uri: str) -> str:
        img = None

        match uri:
            case "https://creativecommons.org/publicdomain/mark/1.0/":
                img = "cc-publicdomain.svg"
            case "http://rightsstatements.org/vocab/NKC/1.0/":
                img = "rs-other-unknown.svg"
            case "http://rightsstatements.org/vocab/CNE/1.0/":
                img = "rs-other-notevaluated.svg"

        if img is not None:
            link_text = f'<img src="{img_base_path}{img}"/>'
        else:
            link_text = uri

        return mo.Html(f"<a href='{uri}' target='_blank'>{link_text}</a>")

    # NOTE: abcbooks class site now uses slugs instead of numeric ids, so current data doesn't support linking
    # directly to books on the class site.
    # If this functionality is desired, we'll need to request an updated version of the data with slugs

    books_df = pl.read_csv(books_file).with_columns(
        # add links to dpul, abc books, image for license
        dpul_link=pl.col.book_id.map_elements(dpul_link),
        license_uri=pl.col.license,
        license=pl.col.license.map_elements(license),
    )

    # display list of books in a nicely formatted table
    book_table = mo.ui.table(
        books_df.select(
            "title",
            "page_count",
            "license",
            "dpul_link",
        ).rename(
            {
                "title": "Title",
                "license": "Rights",
                "dpul_link": "Link",
                "page_count": "Pages",
            }
        ),
        selection=None,  # disable select box
        pagination=False,  # show all rows
        # label="Books",
        show_download=False,
        show_data_types=False,
        column_widths={"Title": 500},
    )

    mo.accordion(
        {
            "Books Included": mo.vstack(
                [
                    mo.md(
                        "This is the full list of the books that have pages included in this notebook, along with the rights status. Use the view link to look at books on Princeton University Library's Digital PUL."
                    ),
                    book_table,
                ]
            )
        }
    )
    return (notebook_location,)


@app.cell(hide_code=True)
def _(mo, notebook_location):
    img_src_prefix = "public/assets"
    if notebook_location.startswith("http"):
        img_src_prefix = f"{notebook_location}/{img_src_prefix}"

    mo.hstack(
        [
            mo.vstack(
                [
                    mo.md(
                        "----\nDeveloped by the [Center for Digital Humanities at Princeton](https://cdh.princeton.edu), 2026."
                    ),
                    mo.md(
                        "Images and metadata are drawn from the [ABC Books collection](https://dpul.princeton.edu/cotsen/browse/abc-books)  of the Cotsen Children's Library, Princeton University."
                    ),
                    mo.md("Tags were exported from the ABC Books course website."),
                    mo.md(
                        "Built with [marimo](https://marimo.io) and [iconoscope](https://github.com/Princeton-CDH/iconoscope). Code for this project is made [available on GitHub](https://github.com/Princeton-CDH/abcbooks) under the [Apache 2.0 license](https://github.com/Princeton-CDH/abcbooks/blob/main/LICENSE)."
                    ),
                ]
            ),
            mo.image(
                src=f"{img_src_prefix}/pul-logo.png",
                height=100,
                alt="Princeton University Libraries",
            ),
            mo.image(
                src=f"{img_src_prefix}/cdh-logo.svg",
                height=100,
                alt="Center for Digital Humanities @ Princeton University",
            ),
        ],
        align="end",
    )
    return


if __name__ == "__main__":
    app.run()
