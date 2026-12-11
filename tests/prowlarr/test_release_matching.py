from shelfmark.metadata_providers import BookMetadata
from shelfmark.release_sources import Release
from shelfmark.release_sources.prowlarr.release_matching import (
    IdentityStatus,
    classify_release_identity,
    release_author_matches_book,
    release_title_matches_book,
)


def _book(title, author=""):
    return BookMetadata(
        provider="hardcover",
        provider_id="test",
        title=title,
        authors=[author] if author else [],
    )


def _release(title, book_title=None):
    extra = {"book_title": book_title} if book_title else {}
    return Release(source="prowlarr", source_id="1", title=title, extra=extra)


def test_release_title_matching_avoids_dune_inside_french_contraction():
    book = _book("Dune", "Frank Herbert")

    assert release_title_matches_book(_release("Dune.Tome.1.Frank.Herbert.FR.epub"), book)
    assert not release_title_matches_book(
        _release("A. Zavarelli - Les Fils souverains, Tome 1 : Le Requiem d'une..."), book
    )
    assert not release_title_matches_book(
        _release("A. Zavarelli - Les Fils souverains, Tome 1 : Le Requiem dune..."), book
    )


def test_release_title_matching_rejects_unrelated_results_for_long_title():
    book = _book("Projet Dernière Chance", "Andy Weir")

    assert release_title_matches_book(_release("Projet.Derniere.Chance.Andy.Weir.FR.epub"), book)
    assert not release_title_matches_book(_release("Stephen Markley - Le déluge [FR] epub"), book)
    assert not release_title_matches_book(
        _release("Accepte-Moi Sans Condition C E Ross 2025 FRENCH Epub-Notag"), book
    )


def test_numeric_title_does_not_match_parenthesized_publication_year():
    book = _book("1984", "George Orwell")

    assert release_title_matches_book(_release("George Orwell - 1984 [EPUB]"), book)
    assert not release_title_matches_book(
        _release("Robert Van Gulik - Meurtre sur un bateau de fleurs - (1984) FR epub"), book
    )


def test_numeric_one_word_title_requires_matching_author():
    book = _book("1984", "George Orwell")

    assert release_title_matches_book(_release("1984.George.Orwell.2013.FR.[EPUB]"), book)
    assert not release_title_matches_book(
        _release("1984 (Derrien) - One Shot - Bds - Fr - EPUB"), book
    )
    assert not release_title_matches_book(_release("1984 - Fido Nesti - BD - FR - PDF"), book)


def test_dune_one_word_title_requires_matching_author():
    book = _book("Dune", "Frank Herbert")

    assert release_title_matches_book(_release("Dune.Tome.1.Frank.Herbert.FR.[EPUB]"), book)
    assert release_title_matches_book(
        _release("Dune, le Roman graphique (T01 à T03) - 2021-2024 [PDF & CBZ] Fr"), book
    )
    assert not release_author_matches_book(
        _release("Dune, le Roman graphique (T01 à T03) - 2021-2024 [PDF & CBZ] Fr"), book
    )
    assert not release_author_matches_book(
        _release("Dune - Maison Harkonnen (T01 à T03) - 2023-2025 [PDF & CBZ] Fr"), book
    )


def test_release_title_matching_uses_enriched_book_title_when_available():
    book = _book("Dune", "Frank Herbert")

    assert release_title_matches_book(
        _release("Dune by Frank Herbert [ENG / EPUB]", book_title="Dune"), book
    )
    assert not release_title_matches_book(
        _release("Random release title", book_title="The Martian"), book
    )


def test_author_match_works_for_long_titles_and_falls_back_when_missing():
    book = _book("Projet Dernière Chance", "Andy Weir")

    assert release_author_matches_book(_release("Projet Dernière Chance - Andy Weir - EPUB"), book)
    assert not release_author_matches_book(_release("Projet Dernière Chance.epub"), book)
    assert release_title_matches_book(_release("Projet Dernière Chance.epub"), book)


def test_release_title_matching_tolerates_missing_apostrophe_in_french_elision():
    book = _book("L'Ogive du jugement dernier", "Matt Dinniman")
    assert release_title_matches_book(
        _release("Dungeon Crawler Carl T02, Logive Du Jugement Dernier [EPUB]"),
        book,
    )


def test_release_title_matching_accepts_exact_series_and_volume_variant():
    book = _book("L'Ogive du jugement dernier", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 2

    assert release_title_matches_book(
        _release("Dungeon Crawler Carl T02 [EPUB]"),
        book,
    )


def test_release_title_matching_does_not_accept_wrong_series_volume():
    book = _book("L'Ogive du jugement dernier", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 2

    assert not release_title_matches_book(
        _release("Dungeon Crawler Carl T03 [EPUB]"),
        book,
    )


def test_series_volume_is_a_hard_constraint_even_when_series_is_the_book_title():
    book = _book("Dungeon Crawler Carl", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 1

    assert release_title_matches_book(
        _release("Dungeon.Crawler.Carl.T01.Matt.Dinniman.FR.EPUB"), book
    )
    assert not release_title_matches_book(
        _release("Dungeon.Crawler.Carl.T05.La.Mascarade.Du.Boucher.Matt.Dinniman.FR.EPUB"),
        book,
    )
    assert not release_title_matches_book(
        _release("Dungeon.Crawler.Carl.T06.L.Oeil.De.La.Veuve.Du.Chaos.FR.EPUB"),
        book,
    )


def test_series_volume_accepts_tracker_title_with_dot_separated_volume_number():
    book = _book("Dungeon Crawler Carl", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 3

    assert release_title_matches_book(
        _release("Dungeon.Crawler.Carl.03.Le.Livre.de.recettes.de.l.Anarchiste.FR.EPUB"),
        book,
    )


def test_release_title_matching_tolerates_reordered_title_tokens():
    book = _book("The Dungeon Crawler Carl", "Matt Dinniman")

    assert release_title_matches_book(
        _release("Matt Dinniman - Carl, Dungeon Crawler - French EPUB"), book
    )


def test_release_title_matching_checks_torrent_title_when_enriched_title_differs():
    book = _book("Le Livre des Anciens", "Mark Lawrence")
    release = _release(
        "Mark Lawrence - Le Livre des Anciens - FR EPUB",
        book_title="The Book of the Ancestor",
    )
    release.extra["torrent_title"] = release.title

    assert release_title_matches_book(release, book)


def test_release_title_matching_does_not_require_author_for_multiword_title():
    book = _book("Le Livre des Anciens", "Mark Lawrence")

    assert release_title_matches_book(_release("Le Livre des Anciens - FR EPUB"), book)


def test_identity_keeps_missing_author_as_uncertain_instead_of_rejecting():
    book = _book("Le Passage", "Justin Cronin")
    verdict = classify_release_identity(_release("Le Passage - FR EPUB"), book)

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "auteur non vérifié" in verdict.message.lower()


def test_identity_rejects_an_explicitly_different_author():
    book = _book("Le Passage", "Justin Cronin")
    release = _release("Le Passage - FR EPUB")
    release.extra["author"] = "John Smith"

    verdict = classify_release_identity(release, book)

    assert verdict.status == IdentityStatus.REJECTED
    assert "John Smith" in verdict.message


def test_identity_accepts_author_with_abbreviated_given_name():
    book = _book("The Tao of Seneca", "Timothy Ferriss")
    release = _release("The Tao of Seneca - FR EPUB")
    release.extra["author"] = "Tim Ferriss"

    verdict = classify_release_identity(release, book)

    assert verdict.status != IdentityStatus.REJECTED


def test_identity_keeps_missing_volume_as_uncertain():
    book = _book("Le Passage", "Justin Cronin")
    book.series_name = "Le Passage"
    book.series_position = 2

    verdict = classify_release_identity(_release("Le Passage - Justin Cronin EPUB"), book)

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "tome 2 non vérifié" in verdict.message.lower()


def test_identity_rejects_a_confirmed_wrong_volume():
    book = _book("Le Passage", "Justin Cronin")
    book.series_name = "Le Passage"
    book.series_position = 2

    verdict = classify_release_identity(_release("Le Passage Tome 3 - Justin Cronin EPUB"), book)

    assert verdict.status == IdentityStatus.REJECTED
    assert "tome 3 détecté" in verdict.message.lower()


def test_matching_isbn_can_confirm_identity_even_when_release_title_is_localized():
    book = _book("The Passage", "Justin Cronin")
    book.isbn_13 = "9780340921234"
    release = _release("Le Passage - Justin Cronin EPUB")
    release.extra["isbn"] = "9780340921234"

    verdict = classify_release_identity(release, book)

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_isbn_10_and_equivalent_isbn_13_confirm_the_same_edition():
    book = _book("The Passage", "Justin Cronin")
    book.isbn_10 = "0340921238"
    release = _release("Le Passage - Justin Cronin EPUB")
    release.extra["isbn"] = "9780340921234"

    verdict = classify_release_identity(release, book)

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_release_author_matches_compact_and_reversed_tracker_names():
    book = _book("Ça", "Stephen King")

    assert release_author_matches_book(_release("Ca.T01.Stephen.King.2010.FR.EPUB"), book)
    assert release_author_matches_book(_release("KingStephen-Ca-T01-2010-FR-EPUB"), book)


def test_volume_parser_does_not_absorb_following_publication_year():
    from shelfmark.release_sources.prowlarr.release_matching import _volume_from_title

    assert _volume_from_title("Ca.T01.Stephen.King.2010.FR.EPUB") == 1
    assert _volume_from_title("La.Cite.des.Tenebres.Tome.03.2010.FR.EPUB") == 3
    assert _volume_from_title("Tome 2.1 - Edition française") == 2.1


def test_numeric_title_does_not_match_a_year_inside_another_title():
    book = _book("1984", "George Orwell")

    assert not release_title_matches_book(
        _release("George.Orwell.De.La.Guerre.Civile.Espagnole.A.1984.Louis.Gill.FR.EPUB"),
        book,
    )
    assert not release_title_matches_book(
        _release("Stephen.King.Christine.1984.FR.EPUB"),
        book,
    )
    assert release_title_matches_book(_release("George.Orwell.1984.2013.FR.EPUB"), book)
    assert release_title_matches_book(_release("OrwellGeorge.1984.Traduction.2018.FR.EPUB"), book)


def test_requested_volume_is_included_in_a_multi_volume_range():
    from shelfmark.release_sources.prowlarr.release_matching import _volume_relation

    book = _book("Dungeon Crawler Carl", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 1

    assert release_title_matches_book(
        _release("Dungeon.Crawler.Carl.[T01.a.T04].Matt.Dinniman.FR.CBZ"),
        book,
    )
    assert (
        _volume_relation("Dungeon.Crawler.Carl.T01.a.T04", "Dungeon Crawler Carl", 3) == "included"
    )


def test_series_number_in_square_brackets_is_detected():
    from shelfmark.release_sources.prowlarr.release_matching import _volume_from_title

    assert (
        _volume_from_title(
            "Dungeon Crawler Carl [02] - Carl's Doomsday Scenario", "Dungeon Crawler Carl"
        )
        == 2
    )


def test_split_edition_numbering_is_uncertain_not_rejected():
    book = _book("L'Assassin du roi", "Robin Hobb")
    book.series_name = "L'Assassin royal"
    book.series_position = 2.1

    verdict = classify_release_identity(
        _release("L.Assassin.Royal.T002.L.Assassin.du.Roi.Robin.Hobb.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "numérotation d’édition" in verdict.message.lower()


def test_bundle_without_explicit_range_remains_a_candidate_for_requested_series_volume():
    book = _book("Le Fléau", "Stephen King")
    book.series_name = "Le Fléau"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("Le.Fleau.Stephen.King.INTEGRALE.FR.EPUB"),
        book,
    )

    assert verdict.status != IdentityStatus.REJECTED


def test_identity_rejects_same_title_with_a_different_trailing_author():
    book = _book("Le Fléau", "Stephen King")

    verdict = classify_release_identity(
        _release("Rougemuraille.T01.Cluny.Le.Fleau.Brian.Jacques.2016.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.REJECTED
    assert "Brian Jacques" in verdict.message


def test_identity_rejects_subtitle_collision_with_another_author():
    book = _book("Le Fléau", "Stephen King")

    verdict = classify_release_identity(
        _release("Le.Choeur.des.dragons.01.Le.fleau.des.rois.Jenn.Lyons.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.REJECTED
    assert "Jenn Lyons" in verdict.message


def test_identity_keeps_graphic_adaptation_as_uncertain():
    book = _book("1984", "George Orwell")

    verdict = classify_release_identity(
        _release("1984.Roman.Graphique.George.Orwell.Fido.Nesti.2020.FR.PDF"),
        book,
    )

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "adaptation" in verdict.message.lower()


def test_single_word_title_is_not_matched_inside_a_dune_contraction_or_subtitle():
    book = _book("Dune", "Frank Herbert")

    assert not release_title_matches_book(
        _release("Chronique.dune.mort.annoncee.Garcia.Marquez.Gabriel.FR.EPUB"),
        book,
    )
    assert not release_title_matches_book(
        _release("Frank.Herbert.Les.Heretiques.De.Dune.2001.FR.EPUB"),
        book,
    )
    assert release_title_matches_book(
        _release("Frank.Herbert.Dune.1965.FR.EPUB"),
        book,
    )


def test_hunger_games_first_volume_release_is_identified_and_sequels_rejected():
    book = _book("Hunger Games - Tome 1", "Suzanne Collins")
    book.series_name = "Hunger Games"
    book.series_position = 1

    first_volume = _release("Hunger.Games.1.Suzanne.Collins.FR.MP3.128kbps-NOTAG")
    second_volume = _release("Hunger.Games.2.L.embrasement.Suzanne.Collins.FR.MP3.128kbps-NOTAG")
    third_volume = _release("Hunger.Games.3.La.revolte.Suzanne.Collins.FR.MP3.128kbps-NOTAG")

    assert classify_release_identity(first_volume, book).status == IdentityStatus.IDENTIFIED
    assert classify_release_identity(second_volume, book).status == IdentityStatus.REJECTED
    assert classify_release_identity(third_volume, book).status == IdentityStatus.REJECTED


def test_named_other_series_works_are_rejected_without_volume_number():
    book = _book("Hunger Games", "Suzanne Collins")
    book.series_name = "Hunger Games"
    book.series_position = 1
    book.series_titles = {
        "target": ["Hunger Games"],
        "2": ["L'Embrasement", "Catching Fire"],
        "3": ["La Révolte", "Mockingjay"],
        "4": [
            "La Ballade du serpent et de l'oiseau chanteur",
            "The Ballad of Songbirds and Snakes",
        ],
        "5": ["Lever de soleil sur la moisson", "Sunrise on the Reaping"],
    }
    releases = [
        "Hunger.Games.L.Embrasement.Suzanne.Collins.FR.MP3",
        "Suzanne.Collins.Hunger.Games.La.Ballade.du.serpent.et.de.l.oiseau.chanteur.FR.MP3",
        "Hunger.Games.Lever.de.Soleil.sur.la.Moisson.Suzanne.Collins.FR.MP3",
    ]
    for title in releases:
        verdict = classify_release_identity(_release(title), book)
        assert verdict.status == IdentityStatus.REJECTED


def test_hunger_games_spinoffs_are_not_matched_by_series_name_alone():
    book = _book("Hunger Games - Tome 1", "Suzanne Collins")
    book.series_name = "Hunger Games"
    book.series_position = 1

    spinoffs = [
        _release(
            "Suzanne.Collins.Hunger.Games.La.ballade.du.serpent.et.de.l.oiseau.chanteur.2020.FR.MP3"
        ),
        _release("Hunger.Games.Lever.De.Soleil.Sur.La.Moisson.Suzanne.Collins.2025.FR.MP3"),
    ]

    for release in spinoffs:
        verdict = classify_release_identity(release, book)
        assert verdict.status == IdentityStatus.REJECTED
        assert not release_title_matches_book(release, book)


def test_hunger_games_french_subtitle_matches_when_series_name_has_leading_article():
    book = _book("The Hunger Games", "Suzanne Collins")
    book.subtitle = "Lever de soleil sur la moisson"
    book.search_title = None
    book.series_name = "The Hunger Games"
    book.series_position = 5

    release = _release(
        "Hunger.Games.Lever.De.Soleil.Sur.La.Moisson.T5.Suzanne.Collins.2025.FR.EPUB"
    )

    assert release_title_matches_book(release, book)
    assert classify_release_identity(release, book).status == IdentityStatus.IDENTIFIED


def test_harry_potter_specific_work_title_overrides_repeated_series_label_aliases():
    book = _book("Harry Potter", "J.K. Rowling")
    book.subtitle = "Harry Potter et la Chambre des Secrets"
    book.search_title = "Harry Potter et la Chambre des Secrets"
    book.series_name = "Harry Potter"
    book.series_position = 2
    book.series_titles = {
        "test": ["Harry Potter", "Harry Potter et la Chambre des Secrets"],
        "first": ["Harry Potter", "Harry Potter à l'école des sorciers"],
        "third": ["Harry Potter", "Harry Potter et le Prisonnier d'Azkaban"],
    }

    exact_work = _release("Harry.Potter.Et.La.Chambre.Des.Secrets.J.K.Rowling.2017.French.EPUB")
    other_work = _release("Harry.Potter.Et.Le.Prisonnier.D.Azkaban.J.K.Rowling.French.EPUB")

    assert release_title_matches_book(exact_work, book)
    assert classify_release_identity(exact_work, book).status == IdentityStatus.IDENTIFIED
    assert classify_release_identity(other_work, book).status == IdentityStatus.REJECTED


def test_first_series_volume_is_identified_when_title_and_author_are_exact():
    book = _book("Dune", "Frank Herbert")
    book.series_name = "Dune"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("Frank.Herbert.Dune.1965.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_passage_trilogy_detects_each_contained_volume():
    from shelfmark.release_sources.prowlarr.release_matching import _volume_relation

    book = _book("Le Passage", "Justin Cronin")
    book.series_name = "Le Passage"
    book.series_position = 1
    release = _release("Trilogie.le.passage.T1.T2.T3.Justin.Cronin.FR.EPUB")

    assert release_title_matches_book(release, book)
    assert classify_release_identity(release, book).status == IdentityStatus.IDENTIFIED
    assert _volume_relation(release.title, "Le Passage", 2) == "included"


def test_passage_title_collision_with_another_author_is_rejected():
    book = _book("Le Passage", "Justin Cronin")

    verdict = classify_release_identity(
        _release("Le.Passage.De.La.Nuit.Haruki.Murakami.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.REJECTED
    assert "Haruki Murakami" in verdict.message


def test_apprenti_assassin_first_volume_matches_french_title_and_series_number():
    book = _book("L'Apprenti assassin", "Robin Hobb")
    book.series_name = "L'Assassin royal"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("L.Assassin.Royal.T001.L.Apprenti.Assassin.Robin.Hobb.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_assassin_du_roi_second_volume_accepts_split_edition_number_as_uncertain():
    book = _book("L'Assassin du roi", "Robin Hobb")
    book.series_name = "L'Assassin royal"
    book.series_position = 2.1

    verdict = classify_release_identity(
        _release("L.Assassin.Royal.T002.L.Assassin.du.Roi.Robin.Hobb.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "numérotation d’édition" in verdict.message.lower()


def test_ca_tome_suffix_matches_release_with_abbreviated_volume_marker():
    book = _book("Ça, Tome 1", "Stephen King")
    book.series_name = "Ça"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("Ca.T01.Stephen.King.2010.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_exact_series_and_explicit_volume_can_identify_without_author_tag():
    book = _book("Dungeon Crawler Carl", "Matt Dinniman")
    book.series_name = "Dungeon Crawler Carl"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("Dungeon.Crawler.Carl.Tome.01.FR.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.IDENTIFIED


def test_dune_cycle_collection_is_kept_uncertain_not_misidentified_as_volume_one():
    book = _book("Dune", "Frank Herbert")
    book.series_name = "Dune"
    book.series_position = 1

    verdict = classify_release_identity(
        _release("Frank.Herbert.Cycle.De.Dune.1965-1985.FRENCH.EPUB"),
        book,
    )

    assert verdict.status == IdentityStatus.UNCERTAIN
    assert "tome 1 non vérifié" in verdict.message.lower()


def test_book_title_saga_is_not_mistaken_for_a_bundle():
    from shelfmark.release_sources.prowlarr.release_matching import _is_bundle_title

    assert not _is_bundle_title("Saga - Tome 02")
    assert _is_bundle_title("Saga complète - Tomes 1 à 3")
