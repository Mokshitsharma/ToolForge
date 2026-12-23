# Ground Truth Tool Selection Review

> Tool-selection reference labels for the 5 reference APIs in the benchmark. They were written by an AI agent, not by a person, and no human has reviewed them.
> Budget: up to 8 tools per API. Labels were selected based on operations a general-purpose agent most needs for core tasks.
> Note: Labels are kept fixed as reference ground truth without modification.

| API | Tool Name (`op_key`) | Method | Endpoint Path | Summary / Description |
|---|---|---|---|---|
| `petstore3` | `findPetsByStatus` | `GET` | `/pet/findByStatus` | Finds Pets by status. |
| `petstore3` | `getPetById` | `GET` | `/pet/{petId}` | Find pet by ID. |
| `petstore3` | `addPet` | `POST` | `/pet` | Add a new pet to the store. |
| `petstore3` | `updatePet` | `PUT` | `/pet` | Update an existing pet. |
| `petstore3` | `deletePet` | `DELETE` | `/pet/{petId}` | Deletes a pet. |
| `petstore3` | `getInventory` | `GET` | `/store/inventory` | Returns pet inventories by status. |
| `petstore3` | `placeOrder` | `POST` | `/store/order` | Place an order for a pet. |
| `petstore3` | `getOrderById` | `GET` | `/store/order/{orderId}` | Find purchase order by ID. |
| `tvmaze` | `get_user_follows_shows` | `GET` | `/user/follows/shows` | List the followed shows |
| `tvmaze` | `put_user_follows_shows_show_id` | `PUT` | `/user/follows/shows/{show_id}` | Follow a show |
| `tvmaze` | `delete_user_follows_shows_show_id` | `DELETE` | `/user/follows/shows/{show_id}` | Unfollow a show |
| `tvmaze` | `get_user_episodes` | `GET` | `/user/episodes` | List the marked episodes |
| `tvmaze` | `put_user_episodes_episode_id` | `PUT` | `/user/episodes/{episode_id}` | Mark an episode |
| `tvmaze` | `get_user_votes_shows` | `GET` | `/user/votes/shows` | List the shows voted for |
| `tvmaze` | `put_user_votes_shows_show_id` | `PUT` | `/user/votes/shows/{show_id}` | Vote for a show |
| `tvmaze` | `get_scrobble_shows_show_id` | `GET` | `/scrobble/shows/{show_id}` | List watched and acquired episodes for a show |
| `circleci` | `get_me` | `GET` | `/me` |  |
| `circleci` | `get_projects` | `GET` | `/projects` |  |
| `circleci` | `get_recent_builds` | `GET` | `/recent-builds` |  |
| `circleci` | `get_project_username_project` | `GET` | `/project/{username}/{project}` |  |
| `circleci` | `get_project_username_project_build_num` | `GET` | `/project/{username}/{project}/{build_num}` |  |
| `circleci` | `post_project_username_project_tree_branch` | `POST` | `/project/{username}/{project}/tree/{branch}` |  |
| `circleci` | `post_project_username_project_build_num_retry` | `POST` | `/project/{username}/{project}/{build_num}/retry` |  |
| `circleci` | `get_project_username_project_build_num_artifacts` | `GET` | `/project/{username}/{project}/{build_num}/artifacts` |  |
| `listennotes` | `search` | `GET` | `/search` | Full-text search |
| `listennotes` | `typeahead` | `GET` | `/typeahead` | Typeahead search |
| `listennotes` | `getBestPodcasts` | `GET` | `/best_podcasts` | Fetch a list of best podcasts by genre |
| `listennotes` | `getPodcastById` | `GET` | `/podcasts/{id}` | Fetch detailed meta data and episodes for a podcast by id |
| `listennotes` | `getEpisodeById` | `GET` | `/episodes/{id}` | Fetch detailed meta data for an episode by id |
| `listennotes` | `getGenres` | `GET` | `/genres` | Fetch a list of podcast genres |
| `listennotes` | `getPodcastRecommendations` | `GET` | `/podcasts/{id}/recommendations` | Fetch recommendations for a podcast |
| `listennotes` | `getCuratedPodcasts` | `GET` | `/curated_podcasts` | Fetch curated lists of podcasts |
| `spotify` | `search` | `GET` | `/search` | Search for Item |
| `spotify` | `get-an-artist` | `GET` | `/artists/{id}` | Get Artist |
| `spotify` | `get-an-artists-top-tracks` | `GET` | `/artists/{id}/top-tracks` | Get Artist's Top Tracks |
| `spotify` | `get-an-album` | `GET` | `/albums/{id}` | Get Album |
| `spotify` | `get-track` | `GET` | `/tracks/{id}` | Get Track |
| `spotify` | `get-playlist` | `GET` | `/playlists/{playlist_id}` | Get Playlist |
| `spotify` | `get-a-list-of-current-users-playlists` | `GET` | `/me/playlists` | Get Current User's Playlists |
| `spotify` | `add-tracks-to-playlist` | `POST` | `/playlists/{playlist_id}/tracks` | Add Items to Playlist |
