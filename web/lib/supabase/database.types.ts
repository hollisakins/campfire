// Generated from the database schema by scripts/sync_db_types.sh. Do not edit.

export type Json = string | number | boolean | null | { [key: string]: Json | undefined } | Json[]

export type Database = {
  
  "public": {
          Tables: {
            "access_codes": {
                  Row: {
                    "code": string,"created_at": string | null,"created_by": string | null,"description": string | null,"expires_at": string | null,"grants_all_programs": boolean | null,"id": string,"is_active": boolean | null,"max_uses": number | null,"program_slugs": (string)[] | null,"use_count": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "code": string,"created_at"?: string | null,"created_by"?: string | null,"description"?: string | null,"expires_at"?: string | null,"grants_all_programs"?: boolean | null,"id"?: string,"is_active"?: boolean | null,"max_uses"?: number | null,"program_slugs"?: (string)[] | null,"use_count"?: number | null
                  }
                  Update: {
                    "code"?: string,"created_at"?: string | null,"created_by"?: string | null,"description"?: string | null,"expires_at"?: string | null,"grants_all_programs"?: boolean | null,"id"?: string,"is_active"?: boolean | null,"max_uses"?: number | null,"program_slugs"?: (string)[] | null,"use_count"?: number | null
                  }
                  Relationships: [
                    
                  ]
                },"api_keys": {
                  Row: {
                    "created_at": string | null,"expires_at": string | null,"id": string,"is_active": boolean | null,"key_hash": string,"key_prefix": string,"last_used_at": string | null,"name": string | null,"rate_limit_per_minute": number | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"expires_at"?: string | null,"id"?: string,"is_active"?: boolean | null,"key_hash": string,"key_prefix": string,"last_used_at"?: string | null,"name"?: string | null,"rate_limit_per_minute"?: number | null,"user_id": string
                  }
                  Update: {
                    "created_at"?: string | null,"expires_at"?: string | null,"id"?: string,"is_active"?: boolean | null,"key_hash"?: string,"key_prefix"?: string,"last_used_at"?: string | null,"name"?: string | null,"rate_limit_per_minute"?: number | null,"user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"archive_collections": {
                  Row: {
                    "collected_at": string,"storage_key": string
                  }
                  ComputedFields: never
                  Insert: {
                    "collected_at"?: string,"storage_key": string
                  }
                  Update: {
                    "collected_at"?: string,"storage_key"?: string
                  }
                  Relationships: [
                    
                  ]
                },"catalog_matches": {
                  Row: {
                    "catalog_id": string | null,"catalog_name": string,"created_at": string | null,"dec": number,"field": string,"has_pz": boolean,"match_distance_arcsec": number | null,"match_id": number,"object_id": number | null,"photo_z": number | null,"photo_z_err_hi": number | null,"photo_z_err_lo": number | null,"ra": number,"updated_at": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "catalog_id"?: string | null,"catalog_name": string,"created_at"?: string | null,"dec": number,"field": string,"has_pz"?: boolean,"match_distance_arcsec"?: number | null,"match_id"?: number,"object_id"?: number | null,"photo_z"?: number | null,"photo_z_err_hi"?: number | null,"photo_z_err_lo"?: number | null,"ra": number,"updated_at"?: string | null
                  }
                  Update: {
                    "catalog_id"?: string | null,"catalog_name"?: string,"created_at"?: string | null,"dec"?: number,"field"?: string,"has_pz"?: boolean,"match_distance_arcsec"?: number | null,"match_id"?: number,"object_id"?: number | null,"photo_z"?: number | null,"photo_z_err_hi"?: number | null,"photo_z_err_lo"?: number | null,"ra"?: number,"updated_at"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "catalog_matches_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    }
                  ]
                },"code_redemptions": {
                  Row: {
                    "code_id": string | null,"id": string,"redeemed_at": string | null,"user_id": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "code_id"?: string | null,"id"?: string,"redeemed_at"?: string | null,"user_id"?: string | null
                  }
                  Update: {
                    "code_id"?: string | null,"id"?: string,"redeemed_at"?: string | null,"user_id"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "code_redemptions_code_id_fkey"
      columns: ["code_id"]
isOneToOne: false
      referencedRelation: "access_codes"
      referencedColumns: ["id"]
    }
                  ]
                },"comments": {
                  Row: {
                    "content": string,"created_at": string | null,"deleted_at": string | null,"deleted_by": string | null,"edited_at": string | null,"id": number,"is_deleted": boolean | null,"object_id": number | null,"target_id": number | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "content": string,"created_at"?: string | null,"deleted_at"?: string | null,"deleted_by"?: string | null,"edited_at"?: string | null,"id"?: number,"is_deleted"?: boolean | null,"object_id"?: number | null,"target_id"?: number | null,"user_id": string
                  }
                  Update: {
                    "content"?: string,"created_at"?: string | null,"deleted_at"?: string | null,"deleted_by"?: string | null,"edited_at"?: string | null,"id"?: number,"is_deleted"?: boolean | null,"object_id"?: number | null,"target_id"?: number | null,"user_id"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "comments_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    },{
      foreignKeyName: "comments_target_id_fkey"
      columns: ["target_id"]
isOneToOne: false
      referencedRelation: "targets"
      referencedColumns: ["target_id"]
    }
                  ]
                },"deploy_events": {
                  Row: {
                    "action": string,"actor": string | null,"affected_count": number | null,"deployment_id": number | null,"field": string | null,"host": string | null,"id": string,"metadata": Json | null,"object_id": number | null,"observation": string | null,"occurred_at": string,"spectrum_name": string | null,"status_from": string | null,"status_to": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "action": string,"actor"?: string | null,"affected_count"?: number | null,"deployment_id"?: number | null,"field"?: string | null,"host"?: string | null,"id"?: string,"metadata"?: Json | null,"object_id"?: number | null,"observation"?: string | null,"occurred_at"?: string,"spectrum_name"?: string | null,"status_from"?: string | null,"status_to"?: string | null
                  }
                  Update: {
                    "action"?: string,"actor"?: string | null,"affected_count"?: number | null,"deployment_id"?: number | null,"field"?: string | null,"host"?: string | null,"id"?: string,"metadata"?: Json | null,"object_id"?: number | null,"observation"?: string | null,"occurred_at"?: string,"spectrum_name"?: string | null,"status_from"?: string | null,"status_to"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "deploy_events_deployment_id_fkey"
      columns: ["deployment_id"]
isOneToOne: false
      referencedRelation: "deployments"
      referencedColumns: ["id"]
    }
                  ]
                },"deploy_scope_state": {
                  Row: {
                    "heartbeat_at": string | null,"in_progress_by": string | null,"in_progress_host": string | null,"in_progress_since": string | null,"last_actor": string | null,"last_deploy_at": string | null,"scope_key": string,"scope_type": string,"updated_at": string,"version": number
                  }
                  ComputedFields: never
                  Insert: {
                    "heartbeat_at"?: string | null,"in_progress_by"?: string | null,"in_progress_host"?: string | null,"in_progress_since"?: string | null,"last_actor"?: string | null,"last_deploy_at"?: string | null,"scope_key": string,"scope_type": string,"updated_at"?: string,"version"?: number
                  }
                  Update: {
                    "heartbeat_at"?: string | null,"in_progress_by"?: string | null,"in_progress_host"?: string | null,"in_progress_since"?: string | null,"last_actor"?: string | null,"last_deploy_at"?: string | null,"scope_key"?: string,"scope_type"?: string,"updated_at"?: string,"version"?: number
                  }
                  Relationships: [
                    
                  ]
                },"deployments": {
                  Row: {
                    "bkg_overrides": Json | null,"cal_version": string | null,"cfpipe_version": string | null,"changelog": string | null,"completed_at": string | null,"config_snapshot": Json | null,"crds_context": string | null,"deployed_at": string | null,"deployed_by": string | null,"field": string | null,"force_overwrite": boolean | null,"id": number,"instrument": string | null,"n_new_targets": number | null,"n_spectra": number | null,"n_targets": number | null,"observation": string | null,"published_at": string | null,"reduced_at": string | null,"revoked_at": string | null,"source_ids_filter": (number)[] | null,"status": string,"stuck_shutter_sources": Json | null,"stuck_shutters": Json | null,"supabase_only": boolean | null
                  }
                  ComputedFields: never
                  Insert: {
                    "bkg_overrides"?: Json | null,"cal_version"?: string | null,"cfpipe_version"?: string | null,"changelog"?: string | null,"completed_at"?: string | null,"config_snapshot"?: Json | null,"crds_context"?: string | null,"deployed_at"?: string | null,"deployed_by"?: string | null,"field"?: string | null,"force_overwrite"?: boolean | null,"id"?: number,"instrument"?: string | null,"n_new_targets"?: number | null,"n_spectra"?: number | null,"n_targets"?: number | null,"observation"?: string | null,"published_at"?: string | null,"reduced_at"?: string | null,"revoked_at"?: string | null,"source_ids_filter"?: (number)[] | null,"status"?: string,"stuck_shutter_sources"?: Json | null,"stuck_shutters"?: Json | null,"supabase_only"?: boolean | null
                  }
                  Update: {
                    "bkg_overrides"?: Json | null,"cal_version"?: string | null,"cfpipe_version"?: string | null,"changelog"?: string | null,"completed_at"?: string | null,"config_snapshot"?: Json | null,"crds_context"?: string | null,"deployed_at"?: string | null,"deployed_by"?: string | null,"field"?: string | null,"force_overwrite"?: boolean | null,"id"?: number,"instrument"?: string | null,"n_new_targets"?: number | null,"n_spectra"?: number | null,"n_targets"?: number | null,"observation"?: string | null,"published_at"?: string | null,"reduced_at"?: string | null,"revoked_at"?: string | null,"source_ids_filter"?: (number)[] | null,"status"?: string,"stuck_shutter_sources"?: Json | null,"stuck_shutters"?: Json | null,"supabase_only"?: boolean | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "deployments_deployed_by_fkey"
      columns: ["deployed_by"]
isOneToOne: false
      referencedRelation: "user_profiles"
      referencedColumns: ["user_id"]
    },{
      foreignKeyName: "deployments_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "mv_observations_overview"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "deployments_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "observations"
      referencedColumns: ["observation"]
    }
                  ]
                },"device_codes": {
                  Row: {
                    "authorized_at": string | null,"client_ip": string | null,"created_at": string | null,"device_code": string,"expires_at": string,"id": string,"interval_seconds": number | null,"status": string,"user_agent": string | null,"user_code": string,"user_id": string | null,"verification_uri": string
                  }
                  ComputedFields: never
                  Insert: {
                    "authorized_at"?: string | null,"client_ip"?: string | null,"created_at"?: string | null,"device_code": string,"expires_at": string,"id"?: string,"interval_seconds"?: number | null,"status"?: string,"user_agent"?: string | null,"user_code": string,"user_id"?: string | null,"verification_uri": string
                  }
                  Update: {
                    "authorized_at"?: string | null,"client_ip"?: string | null,"created_at"?: string | null,"device_code"?: string,"expires_at"?: string,"id"?: string,"interval_seconds"?: number | null,"status"?: string,"user_agent"?: string | null,"user_code"?: string,"user_id"?: string | null,"verification_uri"?: string
                  }
                  Relationships: [
                    
                  ]
                },"download_log": {
                  Row: {
                    "download_type": string,"file_count": number | null,"filter_snapshot": Json | null,"id": string,"ip_address": string | null,"requested_at": string | null,"target_count": number | null,"target_ids": (string)[] | null,"user_agent": string | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "download_type": string,"file_count"?: number | null,"filter_snapshot"?: Json | null,"id"?: string,"ip_address"?: string | null,"requested_at"?: string | null,"target_count"?: number | null,"target_ids"?: (string)[] | null,"user_agent"?: string | null,"user_id": string
                  }
                  Update: {
                    "download_type"?: string,"file_count"?: number | null,"filter_snapshot"?: Json | null,"id"?: string,"ip_address"?: string | null,"requested_at"?: string | null,"target_count"?: number | null,"target_ids"?: (string)[] | null,"user_agent"?: string | null,"user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_deposit_series": {
                  Row: {
                    "collection": string,"concept_doi": string | null,"concept_recid": string | null,"latest_doi": string | null,"latest_record_id": string | null,"latest_tag": string | null,"provider": string,"sandbox": boolean,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "collection": string,"concept_doi"?: string | null,"concept_recid"?: string | null,"latest_doi"?: string | null,"latest_record_id"?: string | null,"latest_tag"?: string | null,"provider"?: string,"sandbox"?: boolean,"updated_at"?: string
                  }
                  Update: {
                    "collection"?: string,"concept_doi"?: string | null,"concept_recid"?: string | null,"latest_doi"?: string | null,"latest_record_id"?: string | null,"latest_tag"?: string | null,"provider"?: string,"sandbox"?: boolean,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_deposits": {
                  Row: {
                    "activated_at": string | null,"built_at": string | null,"bundle_sha256": string | null,"checked_at": string | null,"checks": Json | null,"checks_bundle_sha256": string | null,"checks_passed": boolean | null,"collection": string,"concept_doi": string | null,"concept_recid": string | null,"created_at": string,"created_by": string | null,"deposited_at": string | null,"deposition_id": string | null,"doi": string | null,"files_sha256": string | null,"metadata_updated_at": string | null,"planned_published_at": string,"provider": string,"record_metadata": Json | null,"record_published_at": string | null,"record_url": string | null,"reserved_at": string | null,"reviewed_at": string | null,"sandbox": boolean,"tag": string,"updated_at": string,"withdrawal_marked_at": string | null,"withdrawal_sent": Json | null
                  }
                  ComputedFields: never
                  Insert: {
                    "activated_at"?: string | null,"built_at"?: string | null,"bundle_sha256"?: string | null,"checked_at"?: string | null,"checks"?: Json | null,"checks_bundle_sha256"?: string | null,"checks_passed"?: boolean | null,"collection": string,"concept_doi"?: string | null,"concept_recid"?: string | null,"created_at"?: string,"created_by"?: string | null,"deposited_at"?: string | null,"deposition_id"?: string | null,"doi"?: string | null,"files_sha256"?: string | null,"metadata_updated_at"?: string | null,"planned_published_at": string,"provider": string,"record_metadata"?: Json | null,"record_published_at"?: string | null,"record_url"?: string | null,"reserved_at"?: string | null,"reviewed_at"?: string | null,"sandbox"?: boolean,"tag": string,"updated_at"?: string,"withdrawal_marked_at"?: string | null,"withdrawal_sent"?: Json | null
                  }
                  Update: {
                    "activated_at"?: string | null,"built_at"?: string | null,"bundle_sha256"?: string | null,"checked_at"?: string | null,"checks"?: Json | null,"checks_bundle_sha256"?: string | null,"checks_passed"?: boolean | null,"collection"?: string,"concept_doi"?: string | null,"concept_recid"?: string | null,"created_at"?: string,"created_by"?: string | null,"deposited_at"?: string | null,"deposition_id"?: string | null,"doi"?: string | null,"files_sha256"?: string | null,"metadata_updated_at"?: string | null,"planned_published_at"?: string,"provider"?: string,"record_metadata"?: Json | null,"record_published_at"?: string | null,"record_url"?: string | null,"reserved_at"?: string | null,"reviewed_at"?: string | null,"sandbox"?: boolean,"tag"?: string,"updated_at"?: string,"withdrawal_marked_at"?: string | null,"withdrawal_sent"?: Json | null
                  }
                  Relationships: [
                    
                  ]
                },"dr_docs": {
                  Row: {
                    "markdown": string,"position": number,"slug": string,"tag": string,"title": string,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "markdown": string,"position"?: number,"slug": string,"tag": string,"title": string,"updated_at"?: string
                  }
                  Update: {
                    "markdown"?: string,"position"?: number,"slug"?: string,"tag"?: string,"title"?: string,"updated_at"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "dr_docs_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "dr_releases"
      referencedColumns: ["tag"]
    },{
      foreignKeyName: "dr_docs_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "releases"
      referencedColumns: ["tag"]
    }
                  ]
                },"dr_errata": {
                  Row: {
                    "body": string,"created_at": string,"dated": string,"id": number,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "body": string,"created_at"?: string,"dated"?: string,"id"?: never,"tag": string
                  }
                  Update: {
                    "body"?: string,"created_at"?: string,"dated"?: string,"id"?: never,"tag"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "dr_errata_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "dr_releases"
      referencedColumns: ["tag"]
    },{
      foreignKeyName: "dr_errata_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "releases"
      referencedColumns: ["tag"]
    }
                  ]
                },"dr_exports": {
                  Row: {
                    "built_at": string | null,"claim_token": string | null,"claimed_at": string | null,"error": string | null,"partition": string,"rows": number | null,"sha256": string | null,"size_bytes": number | null,"state": string,"storage_key": string | null,"stream": string,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "built_at"?: string | null,"claim_token"?: string | null,"claimed_at"?: string | null,"error"?: string | null,"partition": string,"rows"?: number | null,"sha256"?: string | null,"size_bytes"?: number | null,"state"?: string,"storage_key"?: string | null,"stream": string,"tag": string
                  }
                  Update: {
                    "built_at"?: string | null,"claim_token"?: string | null,"claimed_at"?: string | null,"error"?: string | null,"partition"?: string,"rows"?: number | null,"sha256"?: string | null,"size_bytes"?: number | null,"state"?: string,"storage_key"?: string | null,"stream"?: string,"tag"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_fields": {
                  Row: {
                    "center_dec": number | null,"center_ra": number | null,"config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"coverage_area_arcmin2": number | null,"coverage_area_deg2": number | null,"created_at": string | null,"display_name": string | null,"epochs": (string)[],"expmap_pixel_scale_arcsec": number | null,"fiducial_tiles": (string)[],"field": string,"file_globs": (string)[],"filters": (string)[],"footprints": NonNullable<Json>,"hst_program_ids": (number)[],"instrument_coverage": NonNullable<Json>,"jwst_program_ids": (number)[],"latest_deployment_id": number | null,"programs": (string)[],"regions": NonNullable<Json>,"retired_at": string | null,"roman_program_ids": (number)[],"tag": string,"tiles": (string)[]
                  }
                  ComputedFields: never
                  Insert: {
                    "center_dec"?: number | null,"center_ra"?: number | null,"config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"coverage_area_arcmin2"?: number | null,"coverage_area_deg2"?: number | null,"created_at"?: string | null,"display_name"?: string | null,"epochs": (string)[],"expmap_pixel_scale_arcsec"?: number | null,"fiducial_tiles": (string)[],"field": string,"file_globs": (string)[],"filters": (string)[],"footprints"?: NonNullable<Json>,"hst_program_ids"?: (number)[],"instrument_coverage"?: NonNullable<Json>,"jwst_program_ids": (number)[],"latest_deployment_id"?: number | null,"programs": (string)[],"regions"?: NonNullable<Json>,"retired_at"?: string | null,"roman_program_ids"?: (number)[],"tag": string,"tiles": (string)[]
                  }
                  Update: {
                    "center_dec"?: number | null,"center_ra"?: number | null,"config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"coverage_area_arcmin2"?: number | null,"coverage_area_deg2"?: number | null,"created_at"?: string | null,"display_name"?: string | null,"epochs"?: (string)[],"expmap_pixel_scale_arcsec"?: number | null,"fiducial_tiles"?: (string)[],"field"?: string,"file_globs"?: (string)[],"filters"?: (string)[],"footprints"?: NonNullable<Json>,"hst_program_ids"?: (number)[],"instrument_coverage"?: NonNullable<Json>,"jwst_program_ids"?: (number)[],"latest_deployment_id"?: number | null,"programs"?: (string)[],"regions"?: NonNullable<Json>,"retired_at"?: string | null,"roman_program_ids"?: (number)[],"tag"?: string,"tiles"?: (string)[]
                  }
                  Relationships: [
                    
                  ]
                },"dr_filter_options": {
                  Row: {
                    "fields": (string)[] | null,"gratings": (string)[] | null,"id": number | null,"observations": (string)[] | null,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "fields"?: (string)[] | null,"gratings"?: (string)[] | null,"id"?: number | null,"observations"?: (string)[] | null,"tag": string
                  }
                  Update: {
                    "fields"?: (string)[] | null,"gratings"?: (string)[] | null,"id"?: number | null,"observations"?: (string)[] | null,"tag"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_index_schemas": {
                  Row: {
                    "data_model": string,"kind": string,"proprietary_programs": (string)[] | null,"public_programs": (string)[] | null,"schema_name": string,"sealed_at": string | null,"source": NonNullable<Json>,"started_at": string,"state": string,"tables": NonNullable<Json>,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "data_model": string,"kind"?: string,"proprietary_programs"?: (string)[] | null,"public_programs"?: (string)[] | null,"schema_name": string,"sealed_at"?: string | null,"source"?: NonNullable<Json>,"started_at"?: string,"state"?: string,"tables"?: NonNullable<Json>,"tag": string
                  }
                  Update: {
                    "data_model"?: string,"kind"?: string,"proprietary_programs"?: (string)[] | null,"public_programs"?: (string)[] | null,"schema_name"?: string,"sealed_at"?: string | null,"source"?: NonNullable<Json>,"started_at"?: string,"state"?: string,"tables"?: NonNullable<Json>,"tag"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "dr_index_schemas_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "dr_releases"
      referencedColumns: ["tag"]
    },{
      foreignKeyName: "dr_index_schemas_tag_fkey"
      columns: ["tag"]
isOneToOne: false
      referencedRelation: "releases"
      referencedColumns: ["tag"]
    }
                  ]
                },"dr_line_fits": {
                  Row: {
                    "cfpipe_version": string | null,"chi2": number | null,"created_at": string,"dof": number | null,"dv": number | null,"dv_err": number | null,"f_lsf": number | null,"fit_object_name": string | null,"fit_version": string,"fitted_at": string | null,"grating": string,"kin_source": string | null,"n_broad": number,"n_detected": number,"n_lines": number,"object_version": number | null,"observation": string,"program_slug": string,"sigma_v": number | null,"sigma_v_err": number | null,"spectrum_hash": string | null,"spectrum_id": number,"spectrum_science_hash": string | null,"stale_redshift": boolean,"stale_spectrum": boolean,"tag": string,"updated_at": string,"z_fit": number | null,"z_fit_err": number | null,"z_quality": number,"z_source": string,"z_used": number
                  }
                  ComputedFields: never
                  Insert: {
                    "cfpipe_version"?: string | null,"chi2"?: number | null,"created_at": string,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"f_lsf"?: number | null,"fit_object_name"?: string | null,"fit_version": string,"fitted_at"?: string | null,"grating": string,"kin_source"?: string | null,"n_broad": number,"n_detected": number,"n_lines": number,"object_version"?: number | null,"observation": string,"program_slug": string,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"spectrum_hash"?: string | null,"spectrum_id": number,"spectrum_science_hash"?: string | null,"stale_redshift"?: boolean,"stale_spectrum"?: boolean,"tag": string,"updated_at": string,"z_fit"?: number | null,"z_fit_err"?: number | null,"z_quality": number,"z_source": string,"z_used": number
                  }
                  Update: {
                    "cfpipe_version"?: string | null,"chi2"?: number | null,"created_at"?: string,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"f_lsf"?: number | null,"fit_object_name"?: string | null,"fit_version"?: string,"fitted_at"?: string | null,"grating"?: string,"kin_source"?: string | null,"n_broad"?: number,"n_detected"?: number,"n_lines"?: number,"object_version"?: number | null,"observation"?: string,"program_slug"?: string,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"spectrum_hash"?: string | null,"spectrum_id"?: number,"spectrum_science_hash"?: string | null,"stale_redshift"?: boolean,"stale_spectrum"?: boolean,"tag"?: string,"updated_at"?: string,"z_fit"?: number | null,"z_fit_err"?: number | null,"z_quality"?: number,"z_source"?: string,"z_used"?: number
                  }
                  Relationships: [
                    
                  ]
                },"dr_lines": {
                  Row: {
                    "blend_into": string | null,"chi2": number | null,"complex": number | null,"component": string,"cont": number | null,"cont_err": number | null,"dof": number | null,"dv": number | null,"dv_err": number | null,"ew_rest": number | null,"ew_rest_err": number | null,"flags": number,"flux": number | null,"flux_err": number | null,"label": string | null,"line": string,"members": (string)[] | null,"npix": number | null,"object_id": number | null,"sigma_lsf_kms": number | null,"sigma_v": number | null,"sigma_v_err": number | null,"snr": number | null,"spectrum_id": number,"tag": string,"tied_to": string | null,"wave_obs": number | null,"wave_rest": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "blend_into"?: string | null,"chi2"?: number | null,"complex"?: number | null,"component": string,"cont"?: number | null,"cont_err"?: number | null,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"ew_rest"?: number | null,"ew_rest_err"?: number | null,"flags": number,"flux"?: number | null,"flux_err"?: number | null,"label"?: string | null,"line": string,"members"?: (string)[] | null,"npix"?: number | null,"object_id"?: number | null,"sigma_lsf_kms"?: number | null,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"snr"?: number | null,"spectrum_id": number,"tag": string,"tied_to"?: string | null,"wave_obs"?: number | null,"wave_rest"?: number | null
                  }
                  Update: {
                    "blend_into"?: string | null,"chi2"?: number | null,"complex"?: number | null,"component"?: string,"cont"?: number | null,"cont_err"?: number | null,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"ew_rest"?: number | null,"ew_rest_err"?: number | null,"flags"?: number,"flux"?: number | null,"flux_err"?: number | null,"label"?: string | null,"line"?: string,"members"?: (string)[] | null,"npix"?: number | null,"object_id"?: number | null,"sigma_lsf_kms"?: number | null,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"snr"?: number | null,"spectrum_id"?: number,"tag"?: string,"tied_to"?: string | null,"wave_obs"?: number | null,"wave_rest"?: number | null
                  }
                  Relationships: [
                    
                  ]
                },"dr_manifest": {
                  Row: {
                    "archive_key": string | null,"backend": string,"bucket": string,"byte_error": string | null,"byte_state": string,"component": string,"content_hash": string,"delivered_hash": string | null,"delivered_size_bytes": number | null,"field": string | null,"product_type": string,"program_slug": string | null,"registry_id": number | null,"science_hash": string | null,"size_bytes": number | null,"spectrum_name": string | null,"stamped_hash": string | null,"storage_key": string,"tag": string,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "archive_key"?: string | null,"backend": string,"bucket": string,"byte_error"?: string | null,"byte_state"?: string,"component": string,"content_hash": string,"delivered_hash"?: string | null,"delivered_size_bytes"?: number | null,"field"?: string | null,"product_type": string,"program_slug"?: string | null,"registry_id"?: number | null,"science_hash"?: string | null,"size_bytes"?: number | null,"spectrum_name"?: string | null,"stamped_hash"?: string | null,"storage_key": string,"tag": string,"updated_at"?: string
                  }
                  Update: {
                    "archive_key"?: string | null,"backend"?: string,"bucket"?: string,"byte_error"?: string | null,"byte_state"?: string,"component"?: string,"content_hash"?: string,"delivered_hash"?: string | null,"delivered_size_bytes"?: number | null,"field"?: string | null,"product_type"?: string,"program_slug"?: string | null,"registry_id"?: number | null,"science_hash"?: string | null,"size_bytes"?: number | null,"spectrum_name"?: string | null,"stamped_hash"?: string | null,"storage_key"?: string,"tag"?: string,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_mosaics": {
                  Row: {
                    "created_at": string | null,"deploy_status": string,"deployment_id": number | null,"epoch": string,"extension": string,"field": string,"file_path": string,"file_size": number | null,"filter": string,"instrument": string,"mosaic_id": number,"pixel_scale": string,"tag": string,"tile": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"deploy_status": string,"deployment_id"?: number | null,"epoch": string,"extension": string,"field": string,"file_path": string,"file_size"?: number | null,"filter": string,"instrument"?: string,"mosaic_id": number,"pixel_scale": string,"tag": string,"tile": string
                  }
                  Update: {
                    "created_at"?: string | null,"deploy_status"?: string,"deployment_id"?: number | null,"epoch"?: string,"extension"?: string,"field"?: string,"file_path"?: string,"file_size"?: number | null,"filter"?: string,"instrument"?: string,"mosaic_id"?: number,"pixel_scale"?: string,"tag"?: string,"tile"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_objects": {
                  Row: {
                    "created_at": string | null,"dec": number,"evidence_programs": (string)[],"field": string,"gratings": (string)[],"has_published_spectrum": boolean,"inspected_used_auto": boolean,"is_active": boolean,"is_public": boolean,"last_data_change_at": string | null,"last_inspected_at": string | null,"last_inspected_by": string | null,"last_inspected_by_uuid": string | null,"max_exposure_time": number | null,"max_snr": number | null,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_id": number,"object_name": string,"observations": (string)[],"programs": (string)[],"ra": number,"redshift": number | null,"redshift_auto": number | null,"redshift_auto_spectrum_id": number | null,"redshift_inspected": number | null,"redshift_quality": number,"reviewed_spectrum_ids": (number)[] | null,"search_text": string | null,"tag": string,"updated_at": string | null,"version": number
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"dec": number,"evidence_programs"?: (string)[],"field": string,"gratings": (string)[],"has_published_spectrum": boolean,"inspected_used_auto": boolean,"is_active": boolean,"is_public"?: boolean,"last_data_change_at"?: string | null,"last_inspected_at"?: string | null,"last_inspected_by"?: string | null,"last_inspected_by_uuid"?: string | null,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_id": number,"object_name": string,"observations": (string)[],"programs": (string)[],"ra": number,"redshift"?: number | null,"redshift_auto"?: number | null,"redshift_auto_spectrum_id"?: number | null,"redshift_inspected"?: number | null,"redshift_quality": number,"reviewed_spectrum_ids"?: (number)[] | null,"search_text"?: string | null,"tag": string,"updated_at"?: string | null,"version": number
                  }
                  Update: {
                    "created_at"?: string | null,"dec"?: number,"evidence_programs"?: (string)[],"field"?: string,"gratings"?: (string)[],"has_published_spectrum"?: boolean,"inspected_used_auto"?: boolean,"is_active"?: boolean,"is_public"?: boolean,"last_data_change_at"?: string | null,"last_inspected_at"?: string | null,"last_inspected_by"?: string | null,"last_inspected_by_uuid"?: string | null,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra"?: number,"n_targets"?: number,"needs_review"?: boolean,"object_id"?: number,"object_name"?: string,"observations"?: (string)[],"programs"?: (string)[],"ra"?: number,"redshift"?: number | null,"redshift_auto"?: number | null,"redshift_auto_spectrum_id"?: number | null,"redshift_inspected"?: number | null,"redshift_quality"?: number,"reviewed_spectrum_ids"?: (number)[] | null,"search_text"?: string | null,"tag"?: string,"updated_at"?: string | null,"version"?: number
                  }
                  Relationships: [
                    
                  ]
                },"dr_observations": {
                  Row: {
                    "config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"created_at": string | null,"data_subdir": string | null,"field": string,"file_globs": (string)[],"gratings": (string)[],"jwst_program_id": number,"latest_deployment_id": number | null,"observation": string,"pointings": Json | null,"program_slug": string,"retired_at": string | null,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"data_subdir"?: string | null,"field": string,"file_globs": (string)[],"gratings": (string)[],"jwst_program_id": number,"latest_deployment_id"?: number | null,"observation": string,"pointings"?: Json | null,"program_slug": string,"retired_at"?: string | null,"tag": string
                  }
                  Update: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"data_subdir"?: string | null,"field"?: string,"file_globs"?: (string)[],"gratings"?: (string)[],"jwst_program_id"?: number,"latest_deployment_id"?: number | null,"observation"?: string,"pointings"?: Json | null,"program_slug"?: string,"retired_at"?: string | null,"tag"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_programs": {
                  Row: {
                    "config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"created_at": string | null,"cycle": number | null,"description": string | null,"is_public": boolean | null,"pi_name": string | null,"program_name": string,"program_slug": string,"retired_at": string | null,"tag": string
                  }
                  ComputedFields: never
                  Insert: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"cycle"?: number | null,"description"?: string | null,"is_public"?: boolean | null,"pi_name"?: string | null,"program_name": string,"program_slug": string,"retired_at"?: string | null,"tag": string
                  }
                  Update: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"cycle"?: number | null,"description"?: string | null,"is_public"?: boolean | null,"pi_name"?: string | null,"program_name"?: string,"program_slug"?: string,"retired_at"?: string | null,"tag"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_release_totals": {
                  Row: {
                    "counts": NonNullable<Json>,"public_programs": (string)[] | null,"tag": string,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "counts"?: NonNullable<Json>,"public_programs"?: (string)[] | null,"tag": string,"updated_at"?: string
                  }
                  Update: {
                    "counts"?: NonNullable<Json>,"public_programs"?: (string)[] | null,"tag"?: string,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_releases": {
                  Row: {
                    "archive_claim": string | null,"archive_claimed_at": string | null,"authors": Json | null,"bundle": Json | null,"components": NonNullable<Json>,"concept_doi": string | null,"counts": NonNullable<Json>,"created_at": string,"created_by": string | null,"doi": string | null,"doi_rehearsal": boolean,"dr_format_version": number,"error": string | null,"field": string | null,"freeze_duration_ms": number | null,"freeze_requested_by": string | null,"freeze_started_at": string | null,"frozen_at": string | null,"frozen_by": string | null,"known_issues": string | null,"notes": string | null,"page_md": string | null,"page_updated_at": string | null,"published_at": string | null,"published_by": string | null,"replaced_by": string | null,"retired_at": string | null,"retired_by": string | null,"scope": string | null,"snapshot_xmin": number | null,"state": string,"tag": string,"updated_at": string,"version_label": string | null,"withdrawn_affects": string | null,"withdrawn_at": string | null,"withdrawn_by": string | null,"withdrawn_reason": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "archive_claim"?: string | null,"archive_claimed_at"?: string | null,"authors"?: Json | null,"bundle"?: Json | null,"components"?: NonNullable<Json>,"concept_doi"?: string | null,"counts"?: NonNullable<Json>,"created_at"?: string,"created_by"?: string | null,"doi"?: string | null,"doi_rehearsal"?: boolean,"dr_format_version"?: number,"error"?: string | null,"field"?: string | null,"freeze_duration_ms"?: number | null,"freeze_requested_by"?: string | null,"freeze_started_at"?: string | null,"frozen_at"?: string | null,"frozen_by"?: string | null,"known_issues"?: string | null,"notes"?: string | null,"page_md"?: string | null,"page_updated_at"?: string | null,"published_at"?: string | null,"published_by"?: string | null,"replaced_by"?: string | null,"retired_at"?: string | null,"retired_by"?: string | null,"scope"?: string | null,"snapshot_xmin"?: number | null,"state"?: string,"tag": string,"updated_at"?: string,"version_label"?: string | null,"withdrawn_affects"?: string | null,"withdrawn_at"?: string | null,"withdrawn_by"?: string | null,"withdrawn_reason"?: string | null
                  }
                  Update: {
                    "archive_claim"?: string | null,"archive_claimed_at"?: string | null,"authors"?: Json | null,"bundle"?: Json | null,"components"?: NonNullable<Json>,"concept_doi"?: string | null,"counts"?: NonNullable<Json>,"created_at"?: string,"created_by"?: string | null,"doi"?: string | null,"doi_rehearsal"?: boolean,"dr_format_version"?: number,"error"?: string | null,"field"?: string | null,"freeze_duration_ms"?: number | null,"freeze_requested_by"?: string | null,"freeze_started_at"?: string | null,"frozen_at"?: string | null,"frozen_by"?: string | null,"known_issues"?: string | null,"notes"?: string | null,"page_md"?: string | null,"page_updated_at"?: string | null,"published_at"?: string | null,"published_by"?: string | null,"replaced_by"?: string | null,"retired_at"?: string | null,"retired_by"?: string | null,"scope"?: string | null,"snapshot_xmin"?: number | null,"state"?: string,"tag"?: string,"updated_at"?: string,"version_label"?: string | null,"withdrawn_affects"?: string | null,"withdrawn_at"?: string | null,"withdrawn_by"?: string | null,"withdrawn_reason"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "dr_releases_replaced_by_fkey"
      columns: ["replaced_by"]
isOneToOne: false
      referencedRelation: "dr_releases"
      referencedColumns: ["tag"]
    },{
      foreignKeyName: "dr_releases_replaced_by_fkey"
      columns: ["replaced_by"]
isOneToOne: false
      referencedRelation: "releases"
      referencedColumns: ["tag"]
    }
                  ]
                },"dr_shutters": {
                  Row: {
                    "aperture_height_arcsec": number,"aperture_name": string,"aperture_width_arcsec": number,"created_at": string | null,"dec": number,"dither_id": number,"field": string,"has_published_spectrum": boolean,"observation": string,"position_angle": number,"ra": number,"shape": string,"shutter_id": number,"shutter_idx": number,"shutter_state": string,"source_id": number,"tag": string,"target_name": string
                  }
                  ComputedFields: never
                  Insert: {
                    "aperture_height_arcsec": number,"aperture_name": string,"aperture_width_arcsec": number,"created_at"?: string | null,"dec": number,"dither_id": number,"field": string,"has_published_spectrum": boolean,"observation": string,"position_angle": number,"ra": number,"shape"?: string,"shutter_id": number,"shutter_idx": number,"shutter_state": string,"source_id": number,"tag": string,"target_name": string
                  }
                  Update: {
                    "aperture_height_arcsec"?: number,"aperture_name"?: string,"aperture_width_arcsec"?: number,"created_at"?: string | null,"dec"?: number,"dither_id"?: number,"field"?: string,"has_published_spectrum"?: boolean,"observation"?: string,"position_angle"?: number,"ra"?: number,"shape"?: string,"shutter_id"?: number,"shutter_idx"?: number,"shutter_state"?: string,"source_id"?: number,"tag"?: string,"target_name"?: string
                  }
                  Relationships: [
                    
                  ]
                },"dr_spectra": {
                  Row: {
                    "cal_version": string | null,"cfpipe_version": string | null,"chi2_min": number | null,"confidence": number | null,"crds_context": string | null,"created_at": string | null,"date_obs": string | null,"deploy_status": string,"do_not_use": boolean,"do_not_use_at": string | null,"do_not_use_by": string | null,"do_not_use_hash": string | null,"do_not_use_note": string | null,"dq_flags": number,"exposure_time": number | null,"exposures": Json | null,"extraction": string | null,"file_hash": string | null,"file_size": number | null,"filter": string,"fits_path": string,"gap_max": number | null,"gap_min": number | null,"grating": string,"has_bkg_override": boolean | null,"has_stuck_shutter": boolean | null,"is_public": boolean,"mode": string,"observation": string,"program_slug": string,"redshift_auto": number | null,"reduced_at": string | null,"science_hash": string | null,"search_text": string | null,"signal_to_noise": number | null,"spectrum_id": number,"spectrum_name": string | null,"tag": string,"target_name": string,"thumbnail_svg_flambda": string | null,"thumbnail_svg_fnu": string | null,"updated_at": string,"wave_max": number | null,"wave_min": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "cal_version"?: string | null,"cfpipe_version"?: string | null,"chi2_min"?: number | null,"confidence"?: number | null,"crds_context"?: string | null,"created_at"?: string | null,"date_obs"?: string | null,"deploy_status": string,"do_not_use"?: boolean,"do_not_use_at"?: string | null,"do_not_use_by"?: string | null,"do_not_use_hash"?: string | null,"do_not_use_note"?: string | null,"dq_flags": number,"exposure_time"?: number | null,"exposures"?: Json | null,"extraction"?: string | null,"file_hash"?: string | null,"file_size"?: number | null,"filter": string,"fits_path": string,"gap_max"?: number | null,"gap_min"?: number | null,"grating": string,"has_bkg_override"?: boolean | null,"has_stuck_shutter"?: boolean | null,"is_public"?: boolean,"mode"?: string,"observation": string,"program_slug": string,"redshift_auto"?: number | null,"reduced_at"?: string | null,"science_hash"?: string | null,"search_text"?: string | null,"signal_to_noise"?: number | null,"spectrum_id": number,"spectrum_name"?: string | null,"tag": string,"target_name": string,"thumbnail_svg_flambda"?: string | null,"thumbnail_svg_fnu"?: string | null,"updated_at": string,"wave_max"?: number | null,"wave_min"?: number | null
                  }
                  Update: {
                    "cal_version"?: string | null,"cfpipe_version"?: string | null,"chi2_min"?: number | null,"confidence"?: number | null,"crds_context"?: string | null,"created_at"?: string | null,"date_obs"?: string | null,"deploy_status"?: string,"do_not_use"?: boolean,"do_not_use_at"?: string | null,"do_not_use_by"?: string | null,"do_not_use_hash"?: string | null,"do_not_use_note"?: string | null,"dq_flags"?: number,"exposure_time"?: number | null,"exposures"?: Json | null,"extraction"?: string | null,"file_hash"?: string | null,"file_size"?: number | null,"filter"?: string,"fits_path"?: string,"gap_max"?: number | null,"gap_min"?: number | null,"grating"?: string,"has_bkg_override"?: boolean | null,"has_stuck_shutter"?: boolean | null,"is_public"?: boolean,"mode"?: string,"observation"?: string,"program_slug"?: string,"redshift_auto"?: number | null,"reduced_at"?: string | null,"science_hash"?: string | null,"search_text"?: string | null,"signal_to_noise"?: number | null,"spectrum_id"?: number,"spectrum_name"?: string | null,"tag"?: string,"target_name"?: string,"thumbnail_svg_flambda"?: string | null,"thumbnail_svg_fnu"?: string | null,"updated_at"?: string,"wave_max"?: number | null,"wave_min"?: number | null
                  }
                  Relationships: [
                    
                  ]
                },"dr_targets": {
                  Row: {
                    "created_at": string | null,"dec": number,"field": string,"has_published_spectrum": boolean,"is_public": boolean,"max_exposure_time": number | null,"max_snr": number | null,"object_id": number | null,"observation": string,"program_slug": string,"ra": number,"tag": string,"target_id": number,"target_name": string,"updated_at": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"dec": number,"field": string,"has_published_spectrum": boolean,"is_public"?: boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"object_id"?: number | null,"observation": string,"program_slug": string,"ra": number,"tag": string,"target_id": number,"target_name": string,"updated_at"?: string | null
                  }
                  Update: {
                    "created_at"?: string | null,"dec"?: number,"field"?: string,"has_published_spectrum"?: boolean,"is_public"?: boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"object_id"?: number | null,"observation"?: string,"program_slug"?: string,"ra"?: number,"tag"?: string,"target_id"?: number,"target_name"?: string,"updated_at"?: string | null
                  }
                  Relationships: [
                    
                  ]
                },"exposure_wcs": {
                  Row: {
                    "a_order": number | null,"b_order": number | null,"cd1_1": number,"cd1_2": number,"cd2_1": number,"cd2_2": number,"cpdis_tables": (string)[] | null,"created_at": string,"crpix1": number,"crpix2": number,"crval1": number,"crval2": number,"ctype1": string,"ctype2": string,"d2im_tables": (string)[] | null,"field": string,"filename": string,"filter": string,"footprint": (number)[],"instrument": string,"naxis1": number,"naxis2": number,"sip_a": (number)[] | null,"sip_b": (number)[] | null,"wcs_hash": string
                  }
                  ComputedFields: never
                  Insert: {
                    "a_order"?: number | null,"b_order"?: number | null,"cd1_1": number,"cd1_2": number,"cd2_1": number,"cd2_2": number,"cpdis_tables"?: (string)[] | null,"created_at"?: string,"crpix1": number,"crpix2": number,"crval1": number,"crval2": number,"ctype1": string,"ctype2": string,"d2im_tables"?: (string)[] | null,"field": string,"filename": string,"filter": string,"footprint": (number)[],"instrument": string,"naxis1": number,"naxis2": number,"sip_a"?: (number)[] | null,"sip_b"?: (number)[] | null,"wcs_hash": string
                  }
                  Update: {
                    "a_order"?: number | null,"b_order"?: number | null,"cd1_1"?: number,"cd1_2"?: number,"cd2_1"?: number,"cd2_2"?: number,"cpdis_tables"?: (string)[] | null,"created_at"?: string,"crpix1"?: number,"crpix2"?: number,"crval1"?: number,"crval2"?: number,"ctype1"?: string,"ctype2"?: string,"d2im_tables"?: (string)[] | null,"field"?: string,"filename"?: string,"filter"?: string,"footprint"?: (number)[],"instrument"?: string,"naxis1"?: number,"naxis2"?: number,"sip_a"?: (number)[] | null,"sip_b"?: (number)[] | null,"wcs_hash"?: string
                  }
                  Relationships: [
                    
                  ]
                },"exposures": {
                  Row: {
                    "correction": string,"created_at": string | null,"date_obs": string | null,"dec_center": number | null,"detector": string,"exposure_time": number | null,"field": string,"filename": string,"filter": string,"full_png_path": string | null,"id": number,"image_height": number | null,"image_width": number | null,"instrument": string,"mask_regions": Json | null,"mask_seed_hash": string | null,"notes": string | null,"png_path": string | null,"ra_center": number | null,"review_decided_at": string | null,"review_status": string,"stage": string,"updated_at": string | null,"visit": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "correction"?: string,"created_at"?: string | null,"date_obs"?: string | null,"dec_center"?: number | null,"detector": string,"exposure_time"?: number | null,"field": string,"filename": string,"filter": string,"full_png_path"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"instrument"?: string,"mask_regions"?: Json | null,"mask_seed_hash"?: string | null,"notes"?: string | null,"png_path"?: string | null,"ra_center"?: number | null,"review_decided_at"?: string | null,"review_status"?: string,"stage"?: string,"updated_at"?: string | null,"visit"?: string | null
                  }
                  Update: {
                    "correction"?: string,"created_at"?: string | null,"date_obs"?: string | null,"dec_center"?: number | null,"detector"?: string,"exposure_time"?: number | null,"field"?: string,"filename"?: string,"filter"?: string,"full_png_path"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"instrument"?: string,"mask_regions"?: Json | null,"mask_seed_hash"?: string | null,"notes"?: string | null,"png_path"?: string | null,"ra_center"?: number | null,"review_decided_at"?: string | null,"review_status"?: string,"stage"?: string,"updated_at"?: string | null,"visit"?: string | null
                  }
                  Relationships: [
                    
                  ]
                },"fields": {
                  Row: {
                    "center_dec": number | null,"center_ra": number | null,"config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"coverage_area_arcmin2": number | null,"coverage_area_deg2": number | null,"created_at": string | null,"display_name": string | null,"epochs": (string)[],"expmap_pixel_scale_arcsec": number | null,"fiducial_tiles": (string)[],"field": string,"file_globs": (string)[],"filters": (string)[],"footprints": NonNullable<Json>,"hst_program_ids": (number)[],"instrument_coverage": NonNullable<Json>,"jwst_program_ids": (number)[],"latest_deployment_id": number | null,"programs": (string)[],"regions": NonNullable<Json>,"retired_at": string | null,"roman_program_ids": (number)[],"tiles": (string)[]
                  }
                  ComputedFields: never
                  Insert: {
                    "center_dec"?: number | null,"center_ra"?: number | null,"config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"coverage_area_arcmin2"?: number | null,"coverage_area_deg2"?: number | null,"created_at"?: string | null,"display_name"?: string | null,"epochs"?: (string)[],"expmap_pixel_scale_arcsec"?: number | null,"fiducial_tiles"?: (string)[],"field": string,"file_globs"?: (string)[],"filters"?: (string)[],"footprints"?: NonNullable<Json>,"hst_program_ids"?: (number)[],"instrument_coverage"?: NonNullable<Json>,"jwst_program_ids"?: (number)[],"latest_deployment_id"?: number | null,"programs"?: (string)[],"regions"?: NonNullable<Json>,"retired_at"?: string | null,"roman_program_ids"?: (number)[],"tiles"?: (string)[]
                  }
                  Update: {
                    "center_dec"?: number | null,"center_ra"?: number | null,"config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"coverage_area_arcmin2"?: number | null,"coverage_area_deg2"?: number | null,"created_at"?: string | null,"display_name"?: string | null,"epochs"?: (string)[],"expmap_pixel_scale_arcsec"?: number | null,"fiducial_tiles"?: (string)[],"field"?: string,"file_globs"?: (string)[],"filters"?: (string)[],"footprints"?: NonNullable<Json>,"hst_program_ids"?: (number)[],"instrument_coverage"?: NonNullable<Json>,"jwst_program_ids"?: (number)[],"latest_deployment_id"?: number | null,"programs"?: (string)[],"regions"?: NonNullable<Json>,"retired_at"?: string | null,"roman_program_ids"?: (number)[],"tiles"?: (string)[]
                  }
                  Relationships: [
                    {
      foreignKeyName: "fields_latest_deployment_fkey"
      columns: ["latest_deployment_id"]
isOneToOne: false
      referencedRelation: "deployments"
      referencedColumns: ["id"]
    }
                  ]
                },"fitsgl_datasets": {
                  Row: {
                    "band_scales": NonNullable<Json>,"bands": (string)[],"deployed_at": string,"field": string,"fitsgl_json_url": string,"is_default": boolean,"kind": string,"pixel_scale": string,"prefix": string,"schema_version": number,"source_hashes": NonNullable<Json>,"tile": string | null,"tiles": (string)[]
                  }
                  ComputedFields: never
                  Insert: {
                    "band_scales"?: NonNullable<Json>,"bands": (string)[],"deployed_at"?: string,"field": string,"fitsgl_json_url": string,"is_default"?: boolean,"kind": string,"pixel_scale": string,"prefix": string,"schema_version"?: number,"source_hashes": NonNullable<Json>,"tile"?: string | null,"tiles": (string)[]
                  }
                  Update: {
                    "band_scales"?: NonNullable<Json>,"bands"?: (string)[],"deployed_at"?: string,"field"?: string,"fitsgl_json_url"?: string,"is_default"?: boolean,"kind"?: string,"pixel_scale"?: string,"prefix"?: string,"schema_version"?: number,"source_hashes"?: NonNullable<Json>,"tile"?: string | null,"tiles"?: (string)[]
                  }
                  Relationships: [
                    
                  ]
                },"flag_audit_log": {
                  Row: {
                    "changed_at": string | null,"field_name": string,"id": number,"new_value": number | null,"object_id": number | null,"old_value": number | null,"spectrum_id": number | null,"target_id": number | null,"user_id": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "changed_at"?: string | null,"field_name": string,"id"?: number,"new_value"?: number | null,"object_id"?: number | null,"old_value"?: number | null,"spectrum_id"?: number | null,"target_id"?: number | null,"user_id"?: string | null
                  }
                  Update: {
                    "changed_at"?: string | null,"field_name"?: string,"id"?: number,"new_value"?: number | null,"object_id"?: number | null,"old_value"?: number | null,"spectrum_id"?: number | null,"target_id"?: number | null,"user_id"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "flag_audit_log_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    },{
      foreignKeyName: "flag_audit_log_spectrum_id_fkey"
      columns: ["spectrum_id"]
isOneToOne: false
      referencedRelation: "spectra"
      referencedColumns: ["spectrum_id"]
    },{
      foreignKeyName: "flag_audit_log_target_id_fkey"
      columns: ["target_id"]
isOneToOne: false
      referencedRelation: "targets"
      referencedColumns: ["target_id"]
    }
                  ]
                },"flag_definitions": {
                  Row: {
                    "bit_position": number | null,"category": string,"color": string | null,"description": string | null,"icon": string | null,"label": string,"short_label": string | null,"value": number
                  }
                  ComputedFields: never
                  Insert: {
                    "bit_position"?: number | null,"category": string,"color"?: string | null,"description"?: string | null,"icon"?: string | null,"label": string,"short_label"?: string | null,"value": number
                  }
                  Update: {
                    "bit_position"?: number | null,"category"?: string,"color"?: string | null,"description"?: string | null,"icon"?: string | null,"label"?: string,"short_label"?: string | null,"value"?: number
                  }
                  Relationships: [
                    
                  ]
                },"inspection_access_requests": {
                  Row: {
                    "created_at": string | null,"id": number,"message": string | null,"reviewed_at": string | null,"reviewed_by": string | null,"status": string,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"id"?: number,"message"?: string | null,"reviewed_at"?: string | null,"reviewed_by"?: string | null,"status"?: string,"user_id": string
                  }
                  Update: {
                    "created_at"?: string | null,"id"?: number,"message"?: string | null,"reviewed_at"?: string | null,"reviewed_by"?: string | null,"status"?: string,"user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"line_fits": {
                  Row: {
                    "cfpipe_version": string | null,"chi2": number | null,"created_at": string,"dof": number | null,"dv": number | null,"dv_err": number | null,"f_lsf": number | null,"fit_object_name": string | null,"fit_version": string,"fitted_at": string | null,"grating": string,"kin_source": string | null,"n_broad": number,"n_detected": number,"n_lines": number,"object_version": number | null,"observation": string,"program_slug": string,"sigma_v": number | null,"sigma_v_err": number | null,"spectrum_hash": string | null,"spectrum_id": number,"spectrum_science_hash": string | null,"stale_redshift": boolean,"updated_at": string,"z_fit": number | null,"z_fit_err": number | null,"z_quality": number,"z_source": string,"z_used": number
                  }
                  ComputedFields: never
                  Insert: {
                    "cfpipe_version"?: string | null,"chi2"?: number | null,"created_at"?: string,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"f_lsf"?: number | null,"fit_object_name"?: string | null,"fit_version": string,"fitted_at"?: string | null,"grating": string,"kin_source"?: string | null,"n_broad"?: number,"n_detected"?: number,"n_lines"?: number,"object_version"?: number | null,"observation": string,"program_slug": string,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"spectrum_hash"?: string | null,"spectrum_id": number,"spectrum_science_hash"?: string | null,"stale_redshift"?: boolean,"updated_at"?: string,"z_fit"?: number | null,"z_fit_err"?: number | null,"z_quality"?: number,"z_source"?: string,"z_used": number
                  }
                  Update: {
                    "cfpipe_version"?: string | null,"chi2"?: number | null,"created_at"?: string,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"f_lsf"?: number | null,"fit_object_name"?: string | null,"fit_version"?: string,"fitted_at"?: string | null,"grating"?: string,"kin_source"?: string | null,"n_broad"?: number,"n_detected"?: number,"n_lines"?: number,"object_version"?: number | null,"observation"?: string,"program_slug"?: string,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"spectrum_hash"?: string | null,"spectrum_id"?: number,"spectrum_science_hash"?: string | null,"stale_redshift"?: boolean,"updated_at"?: string,"z_fit"?: number | null,"z_fit_err"?: number | null,"z_quality"?: number,"z_source"?: string,"z_used"?: number
                  }
                  Relationships: [
                    {
      foreignKeyName: "line_fits_spectrum_id_fkey"
      columns: ["spectrum_id"]
isOneToOne: true
      referencedRelation: "spectra"
      referencedColumns: ["spectrum_id"]
    }
                  ]
                },"lines": {
                  Row: {
                    "blend_into": string | null,"chi2": number | null,"complex": number | null,"component": string,"cont": number | null,"cont_err": number | null,"dof": number | null,"dv": number | null,"dv_err": number | null,"ew_rest": number | null,"ew_rest_err": number | null,"flags": number,"flux": number | null,"flux_err": number | null,"label": string | null,"line": string,"members": (string)[] | null,"npix": number | null,"object_id": number | null,"sigma_lsf_kms": number | null,"sigma_v": number | null,"sigma_v_err": number | null,"snr": number | null,"spectrum_id": number,"tied_to": string | null,"wave_obs": number | null,"wave_rest": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "blend_into"?: string | null,"chi2"?: number | null,"complex"?: number | null,"component"?: string,"cont"?: number | null,"cont_err"?: number | null,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"ew_rest"?: number | null,"ew_rest_err"?: number | null,"flags"?: number,"flux"?: number | null,"flux_err"?: number | null,"label"?: string | null,"line": string,"members"?: (string)[] | null,"npix"?: number | null,"object_id"?: number | null,"sigma_lsf_kms"?: number | null,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"snr"?: number | null,"spectrum_id": number,"tied_to"?: string | null,"wave_obs"?: number | null,"wave_rest"?: number | null
                  }
                  Update: {
                    "blend_into"?: string | null,"chi2"?: number | null,"complex"?: number | null,"component"?: string,"cont"?: number | null,"cont_err"?: number | null,"dof"?: number | null,"dv"?: number | null,"dv_err"?: number | null,"ew_rest"?: number | null,"ew_rest_err"?: number | null,"flags"?: number,"flux"?: number | null,"flux_err"?: number | null,"label"?: string | null,"line"?: string,"members"?: (string)[] | null,"npix"?: number | null,"object_id"?: number | null,"sigma_lsf_kms"?: number | null,"sigma_v"?: number | null,"sigma_v_err"?: number | null,"snr"?: number | null,"spectrum_id"?: number,"tied_to"?: string | null,"wave_obs"?: number | null,"wave_rest"?: number | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "lines_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    },{
      foreignKeyName: "lines_spectrum_id_fkey"
      columns: ["spectrum_id"]
isOneToOne: false
      referencedRelation: "line_fits"
      referencedColumns: ["spectrum_id"]
    },{
      foreignKeyName: "lines_spectrum_id_fkey"
      columns: ["spectrum_id"]
isOneToOne: false
      referencedRelation: "line_fits_status"
      referencedColumns: ["spectrum_id"]
    }
                  ]
                },"list_audit_log": {
                  Row: {
                    "action": string,"changed_at": string | null,"dec": number | null,"id": number,"list_id": number,"object_id": number | null,"ra": number | null,"user_id": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "action": string,"changed_at"?: string | null,"dec"?: number | null,"id"?: number,"list_id": number,"object_id"?: number | null,"ra"?: number | null,"user_id"?: string | null
                  }
                  Update: {
                    "action"?: string,"changed_at"?: string | null,"dec"?: number | null,"id"?: number,"list_id"?: number,"object_id"?: number | null,"ra"?: number | null,"user_id"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "list_audit_log_list_id_fkey"
      columns: ["list_id"]
isOneToOne: false
      referencedRelation: "object_lists"
      referencedColumns: ["id"]
    }
                  ]
                },"map_layers": {
                  Row: {
                    "created_at": string | null,"dec_max": number,"dec_min": number,"field": string,"filter": string,"id": number,"image_height": number,"image_width": number,"is_default": boolean | null,"max_zoom": number,"min_zoom": number,"ra_max": number,"ra_min": number,"tile_base_url": string,"tile_size": number,"tile_version": number,"total_size_bytes": number | null,"total_tiles": number | null,"wcs_params": NonNullable<Json>
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"dec_max": number,"dec_min": number,"field": string,"filter": string,"id"?: number,"image_height": number,"image_width": number,"is_default"?: boolean | null,"max_zoom": number,"min_zoom": number,"ra_max": number,"ra_min": number,"tile_base_url": string,"tile_size"?: number,"tile_version"?: number,"total_size_bytes"?: number | null,"total_tiles"?: number | null,"wcs_params": NonNullable<Json>
                  }
                  Update: {
                    "created_at"?: string | null,"dec_max"?: number,"dec_min"?: number,"field"?: string,"filter"?: string,"id"?: number,"image_height"?: number,"image_width"?: number,"is_default"?: boolean | null,"max_zoom"?: number,"min_zoom"?: number,"ra_max"?: number,"ra_min"?: number,"tile_base_url"?: string,"tile_size"?: number,"tile_version"?: number,"total_size_bytes"?: number | null,"total_tiles"?: number | null,"wcs_params"?: NonNullable<Json>
                  }
                  Relationships: [
                    
                  ]
                },"mosaic_inputs": {
                  Row: {
                    "calibration_context": string | null,"calibration_software_version": string | null,"date_obs": string | null,"detector": string | null,"filename": string,"manifest_hash": string,"program_id": string | null,"visit": string | null,"wcs_hash": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "calibration_context"?: string | null,"calibration_software_version"?: string | null,"date_obs"?: string | null,"detector"?: string | null,"filename": string,"manifest_hash": string,"program_id"?: string | null,"visit"?: string | null,"wcs_hash"?: string | null
                  }
                  Update: {
                    "calibration_context"?: string | null,"calibration_software_version"?: string | null,"date_obs"?: string | null,"detector"?: string | null,"filename"?: string,"manifest_hash"?: string,"program_id"?: string | null,"visit"?: string | null,"wcs_hash"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "mosaic_inputs_manifest_hash_fkey"
      columns: ["manifest_hash"]
isOneToOne: false
      referencedRelation: "mosaic_manifests"
      referencedColumns: ["manifest_hash"]
    }
                  ]
                },"mosaic_manifests": {
                  Row: {
                    "created_at": string,"epoch": string,"field": string,"filter": string,"instrument": string,"manifest_hash": string,"pipeline_version": string | null,"pixel_scale": string,"storage_key": string,"tile": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string,"epoch"?: string,"field": string,"filter": string,"instrument": string,"manifest_hash": string,"pipeline_version"?: string | null,"pixel_scale": string,"storage_key": string,"tile": string
                  }
                  Update: {
                    "created_at"?: string,"epoch"?: string,"field"?: string,"filter"?: string,"instrument"?: string,"manifest_hash"?: string,"pipeline_version"?: string | null,"pixel_scale"?: string,"storage_key"?: string,"tile"?: string
                  }
                  Relationships: [
                    
                  ]
                },"mosaics": {
                  Row: {
                    "created_at": string | null,"deploy_status": string,"deployment_id": number | null,"epoch": string,"extension": string,"field": string,"file_path": string,"file_size": number | null,"filter": string,"instrument": string,"mosaic_id": number,"pixel_scale": string,"tile": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"deploy_status"?: string,"deployment_id"?: number | null,"epoch"?: string,"extension": string,"field": string,"file_path": string,"file_size"?: number | null,"filter": string,"instrument"?: string,"mosaic_id"?: number,"pixel_scale": string,"tile": string
                  }
                  Update: {
                    "created_at"?: string | null,"deploy_status"?: string,"deployment_id"?: number | null,"epoch"?: string,"extension"?: string,"field"?: string,"file_path"?: string,"file_size"?: number | null,"filter"?: string,"instrument"?: string,"mosaic_id"?: number,"pixel_scale"?: string,"tile"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "mosaics_deployment_id_fkey"
      columns: ["deployment_id"]
isOneToOne: false
      referencedRelation: "deployments"
      referencedColumns: ["id"]
    }
                  ]
                },"nirspec_rate_exposures": {
                  Row: {
                    "created_at": string,"detector": string,"exposure_root": string,"filename": string,"grating": string | null,"id": number,"image_height": number | null,"image_width": number | null,"mask_regions": Json | null,"notes": string | null,"observation": string,"review_status": string,"stage": string,"storage_key": string | null,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string,"detector": string,"exposure_root": string,"filename": string,"grating"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"mask_regions"?: Json | null,"notes"?: string | null,"observation": string,"review_status"?: string,"stage"?: string,"storage_key"?: string | null,"updated_at"?: string
                  }
                  Update: {
                    "created_at"?: string,"detector"?: string,"exposure_root"?: string,"filename"?: string,"grating"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"mask_regions"?: Json | null,"notes"?: string | null,"observation"?: string,"review_status"?: string,"stage"?: string,"storage_key"?: string | null,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"nirspec_source_review": {
                  Row: {
                    "bkg_overrides": Json | null,"created_at": string,"exposure_root": string,"id": number,"notes": string | null,"observation": string,"source_id": number,"stuck_shutters": Json | null,"stuck_source": string | null,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "bkg_overrides"?: Json | null,"created_at"?: string,"exposure_root": string,"id"?: number,"notes"?: string | null,"observation": string,"source_id": number,"stuck_shutters"?: Json | null,"stuck_source"?: string | null,"updated_at"?: string
                  }
                  Update: {
                    "bkg_overrides"?: Json | null,"created_at"?: string,"exposure_root"?: string,"id"?: number,"notes"?: string | null,"observation"?: string,"source_id"?: number,"stuck_shutters"?: Json | null,"stuck_source"?: string | null,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"object_aggregate_mismatches": {
                  Row: {
                    "include_unpublished": boolean,"object_id": number
                  }
                  ComputedFields: never
                  Insert: {
                    "include_unpublished": boolean,"object_id": number
                  }
                  Update: {
                    "include_unpublished"?: boolean,"object_id"?: number
                  }
                  Relationships: [
                    {
      foreignKeyName: "object_aggregate_mismatches_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    }
                  ]
                },"object_list_members": {
                  Row: {
                    "added_at": string | null,"added_by": string | null,"dec": number,"id": number,"list_id": number,"notes": string | null,"object_id": number | null,"ra": number
                  }
                  ComputedFields: never
                  Insert: {
                    "added_at"?: string | null,"added_by"?: string | null,"dec": number,"id"?: number,"list_id": number,"notes"?: string | null,"object_id"?: number | null,"ra": number
                  }
                  Update: {
                    "added_at"?: string | null,"added_by"?: string | null,"dec"?: number,"id"?: number,"list_id"?: number,"notes"?: string | null,"object_id"?: number | null,"ra"?: number
                  }
                  Relationships: [
                    {
      foreignKeyName: "object_list_members_list_id_fkey"
      columns: ["list_id"]
isOneToOne: false
      referencedRelation: "object_lists"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "object_list_members_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    }
                  ]
                },"object_list_shares": {
                  Row: {
                    "granted_at": string | null,"granted_by": string | null,"id": number,"list_id": number,"role": string,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "granted_at"?: string | null,"granted_by"?: string | null,"id"?: number,"list_id": number,"role"?: string,"user_id": string
                  }
                  Update: {
                    "granted_at"?: string | null,"granted_by"?: string | null,"id"?: number,"list_id"?: number,"role"?: string,"user_id"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "object_list_shares_list_id_fkey"
      columns: ["list_id"]
isOneToOne: false
      referencedRelation: "object_lists"
      referencedColumns: ["id"]
    }
                  ]
                },"object_lists": {
                  Row: {
                    "color": string | null,"created_at": string | null,"created_by": string | null,"description": string | null,"icon": string | null,"id": number,"is_system": boolean,"name": string,"slug": string,"updated_at": string | null,"visibility": string
                  }
                  ComputedFields: never
                  Insert: {
                    "color"?: string | null,"created_at"?: string | null,"created_by"?: string | null,"description"?: string | null,"icon"?: string | null,"id"?: number,"is_system"?: boolean,"name": string,"slug": string,"updated_at"?: string | null,"visibility"?: string
                  }
                  Update: {
                    "color"?: string | null,"created_at"?: string | null,"created_by"?: string | null,"description"?: string | null,"icon"?: string | null,"id"?: number,"is_system"?: boolean,"name"?: string,"slug"?: string,"updated_at"?: string | null,"visibility"?: string
                  }
                  Relationships: [
                    
                  ]
                },"object_program_aggregates": {
                  Row: {
                    "gratings": (string)[],"include_unpublished": boolean,"max_exposure_time": number | null,"max_snr": number | null,"n_spectra": number,"n_targets": number,"object_id": number,"observation": string,"program_slug": string,"target_names": (string)[]
                  }
                  ComputedFields: never
                  Insert: {
                    "gratings": (string)[],"include_unpublished": boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra": number,"n_targets": number,"object_id": number,"observation": string,"program_slug": string,"target_names": (string)[]
                  }
                  Update: {
                    "gratings"?: (string)[],"include_unpublished"?: boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra"?: number,"n_targets"?: number,"object_id"?: number,"observation"?: string,"program_slug"?: string,"target_names"?: (string)[]
                  }
                  Relationships: [
                    {
      foreignKeyName: "object_program_aggregates_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    }
                  ]
                },"objects": {
                  Row: {
                    "created_at": string | null,"dec": number,"field": string,"gratings": (string)[],"has_photometry": boolean,"has_published_spectrum": boolean,"inspected_used_auto": boolean,"is_active": boolean,"is_public": boolean,"last_data_change_at": string | null,"last_inspected_at": string | null,"last_inspected_by": string | null,"last_inspected_by_uuid": string | null,"max_exposure_time": number | null,"max_snr": number | null,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_id": number,"object_name": string,"observations": (string)[],"photo_z": number | null,"photo_z_err_hi": number | null,"photo_z_err_lo": number | null,"programs": (string)[],"ra": number,"redshift": number | null,"redshift_auto": number | null,"redshift_auto_spectrum_id": number | null,"redshift_inspected": number | null,"redshift_quality": number,"reviewed_spectrum_ids": (number)[] | null,"search_text": string | null,"updated_at": string | null,"version": number
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"dec": number,"field": string,"gratings"?: (string)[],"has_photometry"?: boolean,"has_published_spectrum"?: boolean,"inspected_used_auto"?: boolean,"is_active"?: boolean,"is_public"?: boolean,"last_data_change_at"?: string | null,"last_inspected_at"?: string | null,"last_inspected_by"?: string | null,"last_inspected_by_uuid"?: string | null,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra"?: number,"n_targets"?: number,"needs_review"?: boolean,"object_id"?: number,"object_name": string,"observations"?: (string)[],"photo_z"?: number | null,"photo_z_err_hi"?: number | null,"photo_z_err_lo"?: number | null,"programs"?: (string)[],"ra": number,"redshift"?: never,"redshift_auto"?: number | null,"redshift_auto_spectrum_id"?: number | null,"redshift_inspected"?: number | null,"redshift_quality"?: number,"reviewed_spectrum_ids"?: (number)[] | null,"search_text"?: string | null,"updated_at"?: string | null,"version"?: number
                  }
                  Update: {
                    "created_at"?: string | null,"dec"?: number,"field"?: string,"gratings"?: (string)[],"has_photometry"?: boolean,"has_published_spectrum"?: boolean,"inspected_used_auto"?: boolean,"is_active"?: boolean,"is_public"?: boolean,"last_data_change_at"?: string | null,"last_inspected_at"?: string | null,"last_inspected_by"?: string | null,"last_inspected_by_uuid"?: string | null,"max_exposure_time"?: number | null,"max_snr"?: number | null,"n_spectra"?: number,"n_targets"?: number,"needs_review"?: boolean,"object_id"?: number,"object_name"?: string,"observations"?: (string)[],"photo_z"?: number | null,"photo_z_err_hi"?: number | null,"photo_z_err_lo"?: number | null,"programs"?: (string)[],"ra"?: number,"redshift"?: never,"redshift_auto"?: number | null,"redshift_auto_spectrum_id"?: number | null,"redshift_inspected"?: number | null,"redshift_quality"?: number,"reviewed_spectrum_ids"?: (number)[] | null,"search_text"?: string | null,"updated_at"?: string | null,"version"?: number
                  }
                  Relationships: [
                    
                  ]
                },"observations": {
                  Row: {
                    "config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"created_at": string | null,"data_subdir": string | null,"field": string,"file_globs": (string)[],"gratings": (string)[],"jwst_program_id": number,"latest_deployment_id": number | null,"observation": string,"pointings": Json | null,"program_slug": string,"retired_at": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"data_subdir"?: string | null,"field": string,"file_globs"?: (string)[],"gratings"?: (string)[],"jwst_program_id": number,"latest_deployment_id"?: number | null,"observation": string,"pointings"?: Json | null,"program_slug": string,"retired_at"?: string | null
                  }
                  Update: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"data_subdir"?: string | null,"field"?: string,"file_globs"?: (string)[],"gratings"?: (string)[],"jwst_program_id"?: number,"latest_deployment_id"?: number | null,"observation"?: string,"pointings"?: Json | null,"program_slug"?: string,"retired_at"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "observations_latest_deployment_fkey"
      columns: ["latest_deployment_id"]
isOneToOne: false
      referencedRelation: "deployments"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "observations_program_slug_fkey"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "mv_programs_overview"
      referencedColumns: ["program_slug"]
    },{
      foreignKeyName: "observations_program_slug_fkey"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "programs"
      referencedColumns: ["program_slug"]
    }
                  ]
                },"password_reset_log": {
                  Row: {
                    "id": string,"ip_address": string | null,"reset_at": string | null,"user_agent": string | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "id"?: string,"ip_address"?: string | null,"reset_at"?: string | null,"user_agent"?: string | null,"user_id": string
                  }
                  Update: {
                    "id"?: string,"ip_address"?: string | null,"reset_at"?: string | null,"user_agent"?: string | null,"user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"pending_invites": {
                  Row: {
                    "accepted_at": string | null,"can_comment": boolean | null,"can_inspect": boolean | null,"created_at": string | null,"email": string,"full_name": string | null,"id": number,"invited_by": string | null,"is_admin": boolean | null,"is_internal": boolean,"program_slugs": (string)[] | null
                  }
                  ComputedFields: never
                  Insert: {
                    "accepted_at"?: string | null,"can_comment"?: boolean | null,"can_inspect"?: boolean | null,"created_at"?: string | null,"email": string,"full_name"?: string | null,"id"?: number,"invited_by"?: string | null,"is_admin"?: boolean | null,"is_internal"?: boolean,"program_slugs"?: (string)[] | null
                  }
                  Update: {
                    "accepted_at"?: string | null,"can_comment"?: boolean | null,"can_inspect"?: boolean | null,"created_at"?: string | null,"email"?: string,"full_name"?: string | null,"id"?: number,"invited_by"?: string | null,"is_admin"?: boolean | null,"is_internal"?: boolean,"program_slugs"?: (string)[] | null
                  }
                  Relationships: [
                    
                  ]
                },"photometry": {
                  Row: {
                    "band": string,"flux": number | null,"flux_err": number | null,"mag": number | null,"match_id": number,"object_id": number | null,"snr": number | null,"wav": number | null,"wav_max": number | null,"wav_min": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "band": string,"flux"?: number | null,"flux_err"?: number | null,"mag"?: never,"match_id": number,"object_id"?: number | null,"snr"?: never,"wav"?: number | null,"wav_max"?: number | null,"wav_min"?: number | null
                  }
                  Update: {
                    "band"?: string,"flux"?: number | null,"flux_err"?: number | null,"mag"?: never,"match_id"?: number,"object_id"?: number | null,"snr"?: never,"wav"?: number | null,"wav_max"?: number | null,"wav_min"?: number | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "photometry_match_id_fkey"
      columns: ["match_id"]
isOneToOne: false
      referencedRelation: "catalog_matches"
      referencedColumns: ["match_id"]
    },{
      foreignKeyName: "photometry_object_id_fkey"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    }
                  ]
                },"pointings": {
                  Row: {
                    "date_obs_end": string | null,"date_obs_start": string | null,"dec": number | null,"exposure_time": number | null,"filters": (string)[] | null,"footprint": (number)[] | null,"gratings": (string)[] | null,"jwst_observation_ids": (string)[] | null,"jwst_program_id": number | null,"msa_metadata_file": string | null,"msa_metadata_id": number | null,"n_dithers": number | null,"n_exposures": number | null,"observation": string,"pointing_id": number,"position_angle": number | null,"ra": number | null,"visit_ids": (string)[] | null
                  }
                  ComputedFields: never
                  Insert: {
                    "date_obs_end"?: string | null,"date_obs_start"?: string | null,"dec"?: number | null,"exposure_time"?: number | null,"filters"?: (string)[] | null,"footprint"?: (number)[] | null,"gratings"?: (string)[] | null,"jwst_observation_ids"?: (string)[] | null,"jwst_program_id"?: number | null,"msa_metadata_file"?: string | null,"msa_metadata_id"?: number | null,"n_dithers"?: number | null,"n_exposures"?: number | null,"observation": string,"pointing_id": number,"position_angle"?: number | null,"ra"?: number | null,"visit_ids"?: (string)[] | null
                  }
                  Update: {
                    "date_obs_end"?: string | null,"date_obs_start"?: string | null,"dec"?: number | null,"exposure_time"?: number | null,"filters"?: (string)[] | null,"footprint"?: (number)[] | null,"gratings"?: (string)[] | null,"jwst_observation_ids"?: (string)[] | null,"jwst_program_id"?: number | null,"msa_metadata_file"?: string | null,"msa_metadata_id"?: number | null,"n_dithers"?: number | null,"n_exposures"?: number | null,"observation"?: string,"pointing_id"?: number,"position_angle"?: number | null,"ra"?: number | null,"visit_ids"?: (string)[] | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "pointings_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "mv_observations_overview"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "pointings_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "observations"
      referencedColumns: ["observation"]
    }
                  ]
                },"programs": {
                  Row: {
                    "config": Json | null,"config_hash": string | null,"config_updated_at": string | null,"created_at": string | null,"cycle": number | null,"description": string | null,"is_public": boolean | null,"pi_name": string | null,"program_name": string,"program_slug": string,"retired_at": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"cycle"?: number | null,"description"?: string | null,"is_public"?: boolean | null,"pi_name"?: string | null,"program_name": string,"program_slug": string,"retired_at"?: string | null
                  }
                  Update: {
                    "config"?: Json | null,"config_hash"?: string | null,"config_updated_at"?: string | null,"created_at"?: string | null,"cycle"?: number | null,"description"?: string | null,"is_public"?: boolean | null,"pi_name"?: string | null,"program_name"?: string,"program_slug"?: string,"retired_at"?: string | null
                  }
                  Relationships: [
                    
                  ]
                },"refresh_tokens": {
                  Row: {
                    "client_ip": string | null,"created_at": string | null,"device_name": string | null,"expires_at": string,"id": string,"is_revoked": boolean | null,"last_used_at": string | null,"replaced_by": string | null,"revoked_at": string | null,"token_hash": string,"user_agent": string | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "client_ip"?: string | null,"created_at"?: string | null,"device_name"?: string | null,"expires_at": string,"id"?: string,"is_revoked"?: boolean | null,"last_used_at"?: string | null,"replaced_by"?: string | null,"revoked_at"?: string | null,"token_hash": string,"user_agent"?: string | null,"user_id": string
                  }
                  Update: {
                    "client_ip"?: string | null,"created_at"?: string | null,"device_name"?: string | null,"expires_at"?: string,"id"?: string,"is_revoked"?: boolean | null,"last_used_at"?: string | null,"replaced_by"?: string | null,"revoked_at"?: string | null,"token_hash"?: string,"user_agent"?: string | null,"user_id"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "refresh_tokens_replaced_by_fkey"
      columns: ["replaced_by"]
isOneToOne: false
      referencedRelation: "refresh_tokens"
      referencedColumns: ["id"]
    }
                  ]
                },"share_links": {
                  Row: {
                    "allow_download": boolean,"created_at": string,"created_by": string,"expires_at": string | null,"field": string | null,"include_drafts": boolean,"label": string,"last_seen_at": string | null,"link_password": string,"link_user_id": string,"observation": string | null,"revoked_at": string | null,"token": string,"view_count": number
                  }
                  ComputedFields: never
                  Insert: {
                    "allow_download"?: boolean,"created_at"?: string,"created_by": string,"expires_at"?: string | null,"field"?: string | null,"include_drafts"?: boolean,"label": string,"last_seen_at"?: string | null,"link_password": string,"link_user_id": string,"observation"?: string | null,"revoked_at"?: string | null,"token": string,"view_count"?: number
                  }
                  Update: {
                    "allow_download"?: boolean,"created_at"?: string,"created_by"?: string,"expires_at"?: string | null,"field"?: string | null,"include_drafts"?: boolean,"label"?: string,"last_seen_at"?: string | null,"link_password"?: string,"link_user_id"?: string,"observation"?: string | null,"revoked_at"?: string | null,"token"?: string,"view_count"?: number
                  }
                  Relationships: [
                    
                  ]
                },"shutters": {
                  Row: {
                    "aperture_height_arcsec": number,"aperture_name": string,"aperture_width_arcsec": number,"created_at": string | null,"dec": number,"dither_id": number,"field": string,"has_published_spectrum": boolean,"observation": string,"position_angle": number,"ra": number,"shape": string,"shutter_id": number,"shutter_idx": number,"shutter_state": string,"source_id": number,"target_name": string
                  }
                  ComputedFields: never
                  Insert: {
                    "aperture_height_arcsec"?: number,"aperture_name"?: string,"aperture_width_arcsec"?: number,"created_at"?: string | null,"dec": number,"dither_id"?: number,"field": string,"has_published_spectrum"?: boolean,"observation": string,"position_angle": number,"ra": number,"shape"?: string,"shutter_id"?: number,"shutter_idx": number,"shutter_state"?: string,"source_id": number,"target_name": string
                  }
                  Update: {
                    "aperture_height_arcsec"?: number,"aperture_name"?: string,"aperture_width_arcsec"?: number,"created_at"?: string | null,"dec"?: number,"dither_id"?: number,"field"?: string,"has_published_spectrum"?: boolean,"observation"?: string,"position_angle"?: number,"ra"?: number,"shape"?: string,"shutter_id"?: number,"shutter_idx"?: number,"shutter_state"?: string,"source_id"?: number,"target_name"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "fk_shutters_observation"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "mv_observations_overview"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "fk_shutters_observation"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "observations"
      referencedColumns: ["observation"]
    }
                  ]
                },"spectra": {
                  Row: {
                    "cal_version": string | null,"cfpipe_version": string | null,"chi2_min": number | null,"confidence": number | null,"crds_context": string | null,"created_at": string | null,"date_obs": string | null,"deploy_status": string,"do_not_use": boolean,"do_not_use_at": string | null,"do_not_use_by": string | null,"do_not_use_hash": string | null,"do_not_use_note": string | null,"dq_flags": number,"exposure_time": number | null,"exposures": Json | null,"extraction": string | null,"file_hash": string | null,"file_size": number | null,"filter": string,"fits_path": string,"gap_max": number | null,"gap_min": number | null,"grating": string,"has_bkg_override": boolean | null,"has_stuck_shutter": boolean | null,"is_public": boolean,"mode": string,"observation": string,"program_slug": string,"redshift_auto": number | null,"reduced_at": string | null,"science_hash": string | null,"search_text": string | null,"signal_to_noise": number | null,"spectrum_id": number,"spectrum_name": string | null,"target_name": string,"thumbnail_svg_flambda": string | null,"thumbnail_svg_fnu": string | null,"updated_at": string,"wave_max": number | null,"wave_min": number | null
                  }
                  ComputedFields: never
                  Insert: {
                    "cal_version"?: string | null,"cfpipe_version"?: string | null,"chi2_min"?: number | null,"confidence"?: number | null,"crds_context"?: string | null,"created_at"?: string | null,"date_obs"?: string | null,"deploy_status"?: string,"do_not_use"?: boolean,"do_not_use_at"?: string | null,"do_not_use_by"?: string | null,"do_not_use_hash"?: string | null,"do_not_use_note"?: string | null,"dq_flags"?: number,"exposure_time"?: number | null,"exposures"?: Json | null,"extraction"?: string | null,"file_hash"?: string | null,"file_size"?: number | null,"filter": string,"fits_path": string,"gap_max"?: number | null,"gap_min"?: number | null,"grating": string,"has_bkg_override"?: boolean | null,"has_stuck_shutter"?: boolean | null,"is_public"?: boolean,"mode"?: string,"observation": string,"program_slug": string,"redshift_auto"?: number | null,"reduced_at"?: string | null,"science_hash"?: string | null,"search_text"?: never,"signal_to_noise"?: number | null,"spectrum_id"?: number,"spectrum_name"?: never,"target_name": string,"thumbnail_svg_flambda"?: string | null,"thumbnail_svg_fnu"?: string | null,"updated_at"?: string,"wave_max"?: number | null,"wave_min"?: number | null
                  }
                  Update: {
                    "cal_version"?: string | null,"cfpipe_version"?: string | null,"chi2_min"?: number | null,"confidence"?: number | null,"crds_context"?: string | null,"created_at"?: string | null,"date_obs"?: string | null,"deploy_status"?: string,"do_not_use"?: boolean,"do_not_use_at"?: string | null,"do_not_use_by"?: string | null,"do_not_use_hash"?: string | null,"do_not_use_note"?: string | null,"dq_flags"?: number,"exposure_time"?: number | null,"exposures"?: Json | null,"extraction"?: string | null,"file_hash"?: string | null,"file_size"?: number | null,"filter"?: string,"fits_path"?: string,"gap_max"?: number | null,"gap_min"?: number | null,"grating"?: string,"has_bkg_override"?: boolean | null,"has_stuck_shutter"?: boolean | null,"is_public"?: boolean,"mode"?: string,"observation"?: string,"program_slug"?: string,"redshift_auto"?: number | null,"reduced_at"?: string | null,"science_hash"?: string | null,"search_text"?: never,"signal_to_noise"?: number | null,"spectrum_id"?: number,"spectrum_name"?: never,"target_name"?: string,"thumbnail_svg_flambda"?: string | null,"thumbnail_svg_fnu"?: string | null,"updated_at"?: string,"wave_max"?: number | null,"wave_min"?: number | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "spectra_target_id_fkey"
      columns: ["target_name"]
isOneToOne: false
      referencedRelation: "targets"
      referencedColumns: ["target_name"]
    }
                  ]
                },"spectrum_exposures": {
                  Row: {
                    "created_at": string,"detector": string,"exp_group": number | null,"exposure_root": string,"filename": string,"grating": string | null,"id": number,"image_height": number | null,"image_width": number | null,"nod": string,"notes": string | null,"observation": string,"review_status": string,"source_id": number,"stage": string,"storage_key": string | null,"updated_at": string
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string,"detector": string,"exp_group"?: number | null,"exposure_root": string,"filename": string,"grating"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"nod": string,"notes"?: string | null,"observation": string,"review_status"?: string,"source_id": number,"stage"?: string,"storage_key"?: string | null,"updated_at"?: string
                  }
                  Update: {
                    "created_at"?: string,"detector"?: string,"exp_group"?: number | null,"exposure_root"?: string,"filename"?: string,"grating"?: string | null,"id"?: number,"image_height"?: number | null,"image_width"?: number | null,"nod"?: string,"notes"?: string | null,"observation"?: string,"review_status"?: string,"source_id"?: number,"stage"?: string,"storage_key"?: string | null,"updated_at"?: string
                  }
                  Relationships: [
                    
                  ]
                },"sql_sessions": {
                  Row: {
                    "backend_pid": number,"opened_at": string,"program_slugs": (string)[] | null,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "backend_pid": number,"opened_at"?: string,"program_slugs"?: (string)[] | null,"user_id": string
                  }
                  Update: {
                    "backend_pid"?: number,"opened_at"?: string,"program_slugs"?: (string)[] | null,"user_id"?: string
                  }
                  Relationships: [
                    
                  ]
                },"storage_objects": {
                  Row: {
                    "archived_at": string | null,"archived_by_deployment": number | null,"archived_from_key": string | null,"backend": string,"bucket": string,"cfpipe_version": string | null,"collect_claim": string | null,"collected_at": string | null,"content_hash": string,"content_type": string,"created_at": string,"deployment_id": number | null,"err_hash": string | null,"exposure_ref": string | null,"field": string | null,"filter": string | null,"id": number,"instrument": string | null,"observation": string | null,"product_type": string,"program_slug": string | null,"root": string,"sci_dq_hash": string | null,"science_hash": string | null,"size_bytes": number,"spectrum_name": string | null,"status": string,"storage_key": string,"stored_size_bytes": number | null,"updated_at": string,"uploaded_by": string | null,"wcs_hash": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "archived_at"?: string | null,"archived_by_deployment"?: number | null,"archived_from_key"?: string | null,"backend": string,"bucket": string,"cfpipe_version"?: string | null,"collect_claim"?: string | null,"collected_at"?: string | null,"content_hash": string,"content_type": string,"created_at"?: string,"deployment_id"?: number | null,"err_hash"?: string | null,"exposure_ref"?: string | null,"field"?: string | null,"filter"?: string | null,"id"?: number,"instrument"?: string | null,"observation"?: string | null,"product_type": string,"program_slug"?: string | null,"root"?: string,"sci_dq_hash"?: string | null,"science_hash"?: string | null,"size_bytes": number,"spectrum_name"?: string | null,"status"?: string,"storage_key": string,"stored_size_bytes"?: number | null,"updated_at"?: string,"uploaded_by"?: string | null,"wcs_hash"?: string | null
                  }
                  Update: {
                    "archived_at"?: string | null,"archived_by_deployment"?: number | null,"archived_from_key"?: string | null,"backend"?: string,"bucket"?: string,"cfpipe_version"?: string | null,"collect_claim"?: string | null,"collected_at"?: string | null,"content_hash"?: string,"content_type"?: string,"created_at"?: string,"deployment_id"?: number | null,"err_hash"?: string | null,"exposure_ref"?: string | null,"field"?: string | null,"filter"?: string | null,"id"?: number,"instrument"?: string | null,"observation"?: string | null,"product_type"?: string,"program_slug"?: string | null,"root"?: string,"sci_dq_hash"?: string | null,"science_hash"?: string | null,"size_bytes"?: number,"spectrum_name"?: string | null,"status"?: string,"storage_key"?: string,"stored_size_bytes"?: number | null,"updated_at"?: string,"uploaded_by"?: string | null,"wcs_hash"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "storage_objects_deployment_id_fkey"
      columns: ["deployment_id"]
isOneToOne: false
      referencedRelation: "deployments"
      referencedColumns: ["id"]
    },{
      foreignKeyName: "storage_objects_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "mv_observations_overview"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "storage_objects_observation_fkey"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "observations"
      referencedColumns: ["observation"]
    }
                  ]
                },"sync_deletions": {
                  Row: {
                    "deleted_at": string,"id": number,"row_id": number,"stream": string
                  }
                  ComputedFields: never
                  Insert: {
                    "deleted_at"?: string,"id"?: never,"row_id": number,"stream": string
                  }
                  Update: {
                    "deleted_at"?: string,"id"?: never,"row_id"?: number,"stream"?: string
                  }
                  Relationships: [
                    
                  ]
                },"sync_snapshots": {
                  Row: {
                    "completed_at": string | null,"created_at": string,"error": string | null,"files": NonNullable<Json>,"format_version": number,"id": number,"public_programs": (string)[],"started_at": string,"status": string
                  }
                  ComputedFields: never
                  Insert: {
                    "completed_at"?: string | null,"created_at"?: string,"error"?: string | null,"files"?: NonNullable<Json>,"format_version": number,"id"?: never,"public_programs": (string)[],"started_at": string,"status"?: string
                  }
                  Update: {
                    "completed_at"?: string | null,"created_at"?: string,"error"?: string | null,"files"?: NonNullable<Json>,"format_version"?: number,"id"?: never,"public_programs"?: (string)[],"started_at"?: string,"status"?: string
                  }
                  Relationships: [
                    
                  ]
                },"targets": {
                  Row: {
                    "created_at": string | null,"dec": number,"field": string,"has_published_spectrum": boolean,"is_public": boolean,"max_exposure_time": number | null,"max_snr": number | null,"object_id": number | null,"observation": string,"program_slug": string,"ra": number,"target_id": number,"target_name": string,"updated_at": string | null
                  }
                  ComputedFields: never
                  Insert: {
                    "created_at"?: string | null,"dec": number,"field": string,"has_published_spectrum"?: boolean,"is_public"?: boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"object_id"?: number | null,"observation": string,"program_slug": string,"ra": number,"target_id"?: number,"target_name": string,"updated_at"?: string | null
                  }
                  Update: {
                    "created_at"?: string | null,"dec"?: number,"field"?: string,"has_published_spectrum"?: boolean,"is_public"?: boolean,"max_exposure_time"?: number | null,"max_snr"?: number | null,"object_id"?: number | null,"observation"?: string,"program_slug"?: string,"ra"?: number,"target_id"?: number,"target_name"?: string,"updated_at"?: string | null
                  }
                  Relationships: [
                    {
      foreignKeyName: "fk_targets_object"
      columns: ["object_id"]
isOneToOne: false
      referencedRelation: "objects"
      referencedColumns: ["object_id"]
    },{
      foreignKeyName: "fk_targets_observation"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "mv_observations_overview"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "fk_targets_observation"
      columns: ["observation"]
isOneToOne: false
      referencedRelation: "observations"
      referencedColumns: ["observation"]
    },{
      foreignKeyName: "fk_targets_program"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "mv_programs_overview"
      referencedColumns: ["program_slug"]
    },{
      foreignKeyName: "fk_targets_program"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "programs"
      referencedColumns: ["program_slug"]
    }
                  ]
                },"user_profiles": {
                  Row: {
                    "can_comment": boolean | null,"can_inspect": boolean | null,"created_at": string | null,"full_name": string,"is_admin": boolean | null,"is_group_account": boolean | null,"is_internal": boolean,"is_link_account": boolean,"preferences": Json | null,"user_id": string,"username": string
                  }
                  ComputedFields: never
                  Insert: {
                    "can_comment"?: boolean | null,"can_inspect"?: boolean | null,"created_at"?: string | null,"full_name": string,"is_admin"?: boolean | null,"is_group_account"?: boolean | null,"is_internal"?: boolean,"is_link_account"?: boolean,"preferences"?: Json | null,"user_id": string,"username": string
                  }
                  Update: {
                    "can_comment"?: boolean | null,"can_inspect"?: boolean | null,"created_at"?: string | null,"full_name"?: string,"is_admin"?: boolean | null,"is_group_account"?: boolean | null,"is_internal"?: boolean,"is_link_account"?: boolean,"preferences"?: Json | null,"user_id"?: string,"username"?: string
                  }
                  Relationships: [
                    
                  ]
                },"user_program_access": {
                  Row: {
                    "granted_at": string | null,"granted_by": string | null,"program_slug": string,"user_id": string
                  }
                  ComputedFields: never
                  Insert: {
                    "granted_at"?: string | null,"granted_by"?: string | null,"program_slug": string,"user_id": string
                  }
                  Update: {
                    "granted_at"?: string | null,"granted_by"?: string | null,"program_slug"?: string,"user_id"?: string
                  }
                  Relationships: [
                    {
      foreignKeyName: "fk_upa_program"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "mv_programs_overview"
      referencedColumns: ["program_slug"]
    },{
      foreignKeyName: "fk_upa_program"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "programs"
      referencedColumns: ["program_slug"]
    }
                  ]
                },"wcs_lookup_tables": {
                  Row: {
                    "cdelt1": number,"cdelt2": number,"created_at": string,"crpix1": number,"crpix2": number,"crval1": number,"crval2": number,"naxis1": number,"naxis2": number,"table_id": string,"table_values": (number)[]
                  }
                  ComputedFields: never
                  Insert: {
                    "cdelt1": number,"cdelt2": number,"created_at"?: string,"crpix1": number,"crpix2": number,"crval1": number,"crval2": number,"naxis1": number,"naxis2": number,"table_id": string,"table_values": (number)[]
                  }
                  Update: {
                    "cdelt1"?: number,"cdelt2"?: number,"created_at"?: string,"crpix1"?: number,"crpix2"?: number,"crval1"?: number,"crval2"?: number,"naxis1"?: number,"naxis2"?: number,"table_id"?: string,"table_values"?: (number)[]
                  }
                  Relationships: [
                    
                  ]
                }
          }
          Views: {
            "exposure_review_progress": {
                  Row: {
                    "approved": number | null,"detector": string | null,"excluded": number | null,"field": string | null,"filter": string | null,"instrument": string | null,"masked": number | null,"needs_correction": number | null,"pending_review": number | null,"total": number | null
                  }
                  ComputedFields: never
                  Relationships: [
                    
                  ]
                },"line_fits_status": {
                  Row: {
                    "current_object_name": string | null,"current_object_version": number | null,"current_quality": number | null,"current_redshift": number | null,"fit_object_name": string | null,"fit_version": string | null,"fitted_at": string | null,"grating": string | null,"object_version": number | null,"observation": string | null,"program_slug": string | null,"spectrum_id": number | null,"stale_redshift": boolean | null,"stale_spectrum": boolean | null,"target_name": string | null,"z_quality": number | null,"z_source": string | null,"z_used": number | null
                  }
                  ComputedFields: never
                  Relationships: [
                    {
      foreignKeyName: "line_fits_spectrum_id_fkey"
      columns: ["spectrum_id"]
isOneToOne: true
      referencedRelation: "spectra"
      referencedColumns: ["spectrum_id"]
    },{
      foreignKeyName: "spectra_target_id_fkey"
      columns: ["target_name"]
isOneToOne: false
      referencedRelation: "targets"
      referencedColumns: ["target_name"]
    }
                  ]
                },"mv_filter_options": {
                  Row: {
                    "fields": (string)[] | null,"gratings": (string)[] | null,"id": number | null,"observations": (string)[] | null,"photometry_bands": (string)[] | null
                  }
                  ComputedFields: never
                  Relationships: [
                    
                  ]
                },"mv_observations_overview": {
                  Row: {
                    "cal_version": string | null,"cfpipe_version": string | null,"crds_context": string | null,"cycle": number | null,"deployed_at": string | null,"deployed_by_full_name": string | null,"deployed_by_username": string | null,"field": string | null,"gratings": (string)[] | null,"last_patch_at": string | null,"n_patches_since_full": number | null,"observation": string | null,"pointing_count": number | null,"pointings": Json | null,"program_name": string | null,"program_slug": string | null,"reduced_at": string | null,"spectrum_count": number | null,"target_count": number | null,"total_size_bytes": number | null
                  }
                  ComputedFields: never
                  Relationships: [
                    {
      foreignKeyName: "observations_program_slug_fkey"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "mv_programs_overview"
      referencedColumns: ["program_slug"]
    },{
      foreignKeyName: "observations_program_slug_fkey"
      columns: ["program_slug"]
isOneToOne: false
      referencedRelation: "programs"
      referencedColumns: ["program_slug"]
    }
                  ]
                },"mv_programs_overview": {
                  Row: {
                    "cycle": number | null,"description": string | null,"fields": (string)[] | null,"gratings": (string)[] | null,"is_public": boolean | null,"jwst_pids": (number)[] | null,"last_reduced_at": string | null,"n_observations": number | null,"observations": (string)[] | null,"pi_name": string | null,"program_name": string | null,"program_slug": string | null,"target_count": number | null
                  }
                  ComputedFields: never
                  Relationships: [
                    
                  ]
                },"releases": {
                  Row: {
                    "collection": string | null,"concept_doi": string | null,"data_model": string | null,"doi": string | null,"doi_rehearsal": boolean | null,"field": string | null,"has_snapshot": boolean | null,"published_at": string | null,"schema_name": string | null,"state": string | null,"tag": string | null,"version": string | null
                  }
                  ComputedFields: never
                  Relationships: [
                    
                  ]
                }
          }
          Functions: {
            "accessible_program_slugs":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"account_reads_live":
{ Args: { "p_user_id": string }; Returns: boolean
                           },
"apply_object_reconciliation":
{ Args: { "p_field": string,"p_inserts"?: Json,"p_orphan_ids"?: (number)[],"p_revivals"?: Json,"p_updated_at"?: string,"p_updates"?: Json }; Returns: Json
                           },
"archive_collectable":
{ Args: { "p_after_id"?: number,"p_limit"?: number }; Returns: {
              "archived_at": string,"archived_from_key": string,"backend": string,"bucket": string,"content_hash": string,"field": string,"filter": string,"id": number,"observation": string,"product_type": string,"size_bytes": number,"status": string,"storage_key": string,"stored_size_bytes": number
            }[]
                           },
"archive_object_references":
{ Args: { "p_archived_from_key": string,"p_content_hash": string,"p_storage_key": string }; Returns: (string)[]
                           },
"archive_register_retained":
{ Args: { "p_row": Json }; Returns: Json
                           },
"authorize_device_code":
{ Args: { "p_user_code": string,"p_user_id": string }; Returns: boolean
                           },
"bands_jsonb_of":
{ Args: { "p_match_id": number }; Returns: Json
                           },
"begin_deploy_scope":
{ Args: { "p_actor"?: string,"p_host"?: string,"p_model_major"?: number,"p_scope_key": string,"p_scope_type": string,"p_steal"?: boolean }; Returns: Json
                           },
"bulk_set_target_object_fks":
{ Args: { "p_pairs": Json,"p_updated_at"?: string }; Returns: undefined
                           },
"can_comment":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"can_inspect":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"can_read_live":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"catalog_match_ids":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs"?: (string)[],"p_root": string,"p_tree": Json,"p_viewer_id"?: string }; Returns: (number)[]
                           },
"catalog_matches_upsert":
{ Args: { "p_rows": Json }; Returns: number
                           },
"catalog_model_version":
{ Args: Record<PropertyKey, never>; Returns: {
              "major": number,"minor": number
            }[]
                           },
"catalog_query_array_literal":
{ Args: { "p_elem_type": string,"p_v": Json }; Returns: string
                           },
"catalog_query_correlations":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"catalog_query_exceptions_sql":
{ Args: { "p_scope": Json }; Returns: string
                           },
"catalog_query_literal":
{ Args: { "p_type": string,"p_v": Json }; Returns: string
                           },
"catalog_query_node_sql":
{ Args: { "p_alias": string,"p_catalog": string,"p_depth": number,"p_idx": number,"p_node": Json,"p_scope"?: Json,"p_table": string }; Returns: string
                           },
"catalog_query_objects":
{ Args: { "p_after_sort_num"?: number,"p_after_sort_text"?: string,"p_after_tiebreak"?: (string)[],"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_include_count"?: boolean,"p_include_unpublished"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_page"?: number,"p_page_size"?: number,"p_program_slugs": (string)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_tree": Json,"p_viewer_id"?: string }; Returns: {
              "has_more": boolean,"next_sort_num": number,"next_sort_text": string,"next_tiebreak": (string)[],"page": number,"page_size": number,"targets": Json,"total_count": number
            }[]
                           },
"catalog_query_scope_sql":
{ Args: { "p_alias": string,"p_catalog": string,"p_scope": Json,"p_table": string }; Returns: string
                           },
"catalog_query_spectra":
{ Args: { "p_after_sort_num"?: number,"p_after_sort_text"?: string,"p_after_tiebreak"?: (string)[],"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_include_count"?: boolean,"p_include_thumbnails"?: boolean,"p_include_unpublished"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_page"?: number,"p_page_size"?: number,"p_program_slugs": (string)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_tree": Json,"p_viewer_id"?: string }; Returns: {
              "has_more": boolean,"next_sort_num": number,"next_sort_text": string,"next_tiebreak": (string)[],"page": number,"page_size": number,"targets": Json,"total_count": number
            }[]
                           },
"catalog_query_whitelist":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"catalog_tree_sql":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs"?: (string)[],"p_root"?: string,"p_tree": Json,"p_viewer_id"?: string }; Returns: string
                           },
"catalog_tree_sql_scoped":
{ Args: { "p_root": string,"p_tree": Json,"v_scope": Json }; Returns: string
                           },
"check_device_code_status":
{ Args: { "p_device_code": string }; Returns: {
              "is_expired": boolean,"status": string,"user_id": string
            }[]
                           },
"claim_deploy_scope":
{ Args: { "p_actor"?: string,"p_expected_version": number,"p_scope_key": string,"p_scope_type": string }; Returns: Json
                           },
"cleanup_expired_device_codes":
{ Args: Record<PropertyKey, never>; Returns: number
                           },
"cleanup_expired_refresh_tokens":
{ Args: Record<PropertyKey, never>; Returns: number
                           },
"compute_object_redshift_auto":
{ Args: { "p_field": string }; Returns: number
                           },
"consume_device_code":
{ Args: { "p_device_code": string }; Returns: string
                           },
"count_distinct_inspected_objects":
{ Args: { "p_user_id": string }; Returns: number
                           },
"db_stall_status":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"deny_device_code":
{ Args: { "p_user_code": string }; Returns: boolean
                           },
"deploy_lease_ttl":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"dr_archive_claim":
{ Args: { "p_claim"?: string,"p_tag": string }; Returns: string
                           },
"dr_archive_collect_begin":
{ Args: { "p_claim"?: string,"p_keys": (string)[],"p_tag"?: string }; Returns: Json
                           },
"dr_archive_collect_finish":
{ Args: { "p_claim"?: string,"p_keys": (string)[],"p_tag"?: string }; Returns: Json
                           },
"dr_archive_collect_verify":
{ Args: { "p_claim": string,"p_keys": (string)[] }; Returns: (string)[]
                           },
"dr_archive_release":
{ Args: { "p_claim": string,"p_tag": string }; Returns: boolean
                           },
"dr_bundle_set":
{ Args: { "p_bundle": Json,"p_tag": string }; Returns: Json
                           },
"dr_bytes_mark":
{ Args: { "p_claim": string,"p_results": Json,"p_tag": string }; Returns: Json
                           },
"dr_bytes_pending":
{ Args: { "p_after"?: string,"p_include_failed"?: boolean,"p_limit"?: number,"p_prefix"?: string,"p_tag": string }; Returns: {
              "backend": string,"bucket": string,"byte_state": string,"component": string,"content_hash": string,"field": string,"known_delivered_hash": string,"page_at": string,"pool": string,"product_type": string,"program_slug": string,"registry": Json,"reuse_archive_key": string,"reuse_candidates": Json,"reuse_size_bytes": number,"reuse_stamped_hash": string,"science_hash": string,"size_bytes": number,"source_key": string,"source_root": string,"source_stored_size": number,"spectrum_name": string,"storage_key": string,"target_collected_at": string
            }[]
                           },
"dr_bytes_summary":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_cron_unschedule":
{ Args: { "p_tag": string }; Returns: undefined
                           },
"dr_deposit_begin":
{ Args: { "p_planned_published_at"?: string,"p_provider": string,"p_sandbox"?: boolean,"p_tag": string }; Returns: Json
                           },
"dr_deposit_discard":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_deposit_series_set":
{ Args: { "p_collection": string,"p_patch": Json,"p_sandbox": boolean }; Returns: Json
                           },
"dr_deposit_set":
{ Args: { "p_patch": Json,"p_tag": string }; Returns: Json
                           },
"dr_derive_state":
{ Args: { "p_tag": string }; Returns: string
                           },
"dr_diff":
{ Args: { "p_limit"?: number,"p_tag": string }; Returns: Json
                           },
"dr_docs_set":
{ Args: { "p_docs": Json,"p_tag": string }; Returns: Json
                           },
"dr_doi_set":
{ Args: { "p_concept_doi"?: string,"p_doi": string,"p_tag": string }; Returns: Json
                           },
"dr_enqueue_freeze":
{ Args: { "p_components": Json,"p_inline"?: boolean,"p_notes"?: string,"p_tag": string,"p_version_label"?: string }; Returns: Json
                           },
"dr_erratum_add":
{ Args: { "p_body": string,"p_dated"?: string,"p_tag": string }; Returns: Json
                           },
"dr_erratum_remove":
{ Args: { "p_id": number }; Returns: Json
                           },
"dr_export_begin":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_export_content_key":
{ Args: { "p_base": string,"p_claim": string,"p_sha256": string }; Returns: string
                           },
"dr_export_invalidate":
{ Args: { "p_partition"?: string,"p_stream"?: string,"p_tag": string }; Returns: Json
                           },
"dr_export_key":
{ Args: { "p_partition": string,"p_stream": string,"p_tag": string }; Returns: string
                           },
"dr_export_mark":
{ Args: { "p_claim"?: string,"p_error"?: string,"p_partition": string,"p_rows"?: number,"p_sha256"?: string,"p_size_bytes"?: number,"p_state": string,"p_stream": string,"p_tag": string }; Returns: Json
                           },
"dr_export_partitions":
{ Args: { "p_tag": string }; Returns: {
              "n_rows": number,"partition": string,"storage_key": string,"stream": string
            }[]
                           },
"dr_export_rows":
{ Args: { "p_after"?: string,"p_limit"?: number,"p_partition": string,"p_stream": string,"p_tag": string }; Returns: {
              "next_cursor": string,"row_json": Json
            }[]
                           },
"dr_export_status":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_field_product_types":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"dr_freeze_job":
{ Args: { "p_tag": string }; Returns: undefined
                           },
"dr_imaging_shapes":
{ Args: { "p_tags": (string)[] }; Returns: {
              "filters": number,"instruments": (string)[],"tag": string,"tiles": number
            }[]
                           },
"dr_index_begin":
{ Args: { "p_data_model": string,"p_kind": string,"p_source"?: Json,"p_tables": Json,"p_tag": string }; Returns: string
                           },
"dr_index_drop":
{ Args: { "p_kind": string,"p_tag": string }; Returns: (string)[]
                           },
"dr_index_drop_internal":
{ Args: { "p_kind"?: string,"p_tag": string }; Returns: (string)[]
                           },
"dr_index_load":
{ Args: { "p_kind": string,"p_rows": Json,"p_table": string,"p_tag": string }; Returns: number
                           },
"dr_index_reader_grants":
{ Args: { "p_tag": string }; Returns: undefined
                           },
"dr_index_schema_name":
{ Args: { "p_kind": string,"p_tag": string }; Returns: string
                           },
"dr_index_seal":
{ Args: { "p_kind": string,"p_tag": string }; Returns: Json
                           },
"dr_member_pool":
{ Args: { "p_program_slug": string,"p_public_programs": (string)[] }; Returns: string
                           },
"dr_object_redshift_source":
{ Args: { "p_object_id": number,"p_programs": (string)[],"p_tag": string }; Returns: string
                           },
"dr_observation_references":
{ Args: { "p_observation": string }; Returns: {
              "blocks": boolean,"n_members": number,"n_spectra": number,"n_unarchived": number,"state": string,"tag": string
            }[]
                           },
"dr_page_has_placeholder":
{ Args: { "p_markdown": string }; Returns: boolean
                           },
"dr_page_set":
{ Args: { "p_assets"?: Json,"p_markdown": string,"p_tag": string }; Returns: Json
                           },
"dr_parse_components":
{ Args: { "p_components": Json }; Returns: Record<string, unknown>
                           },
"dr_program_roster":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_public_programs":
{ Args: { "p_tag": string }; Returns: (string)[]
                           },
"dr_publish":
{ Args: { "p_doi"?: string,"p_known_issues"?: string,"p_rehearsal"?: boolean,"p_tag": string }; Returns: Json
                           },
"dr_publish_checks_set":
{ Args: { "p_bundle_sha256"?: string,"p_checks": Json,"p_tag": string }; Returns: Json
                           },
"dr_purge_archive_plan":
{ Args: { "p_after_id"?: number,"p_limit"?: number,"p_tag": string }; Returns: {
              "backend": string,"bucket": string,"content_hash": string,"id": number,"product_type": string,"size_bytes": number,"status": string,"storage_key": string,"stored_size_bytes": number
            }[]
                           },
"dr_purge_release":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_query_schema_listed":
{ Args: { "p_schema": string }; Returns: boolean
                           },
"dr_readable_release_programs":
{ Args: Record<PropertyKey, never>; Returns: {
              "program_slug": string,"tag": string
            }[]
                           },
"dr_readiness":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"dr_refuse_published_record":
{ Args: { "p_tag": string }; Returns: undefined
                           },
"dr_release_counts_public":
{ Args: { "p_tag": string,"p_totals": Json }; Returns: Json
                           },
"dr_release_notice":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_require_admin":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"dr_retire":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_retire_archive_plan":
{ Args: { "p_after_id"?: number,"p_limit"?: number,"p_tag": string }; Returns: {
              "backend": string,"bucket": string,"content_hash": string,"id": number,"product_type": string,"size_bytes": number,"status": string,"storage_key": string,"stored_size_bytes": number
            }[]
                           },
"dr_retire_facts":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_retired_product_types":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"dr_schema_from_sql":
{ Args: { "p_schema": string,"p_table": string }; Returns: string
                           },
"dr_schema_neighbors":
{ Args: { "p_direction": string,"p_name": string,"p_name_col": string,"p_schema": string,"p_sort": string,"p_table": string,"p_tree": Json }; Returns: Json
                           },
"dr_schema_query":
{ Args: { "p_after": Json,"p_count": boolean,"p_direction": string,"p_limit": number,"p_offset": number,"p_schema": string,"p_sort": string,"p_table": string,"p_tree": Json }; Returns: Json
                           },
"dr_schema_sort_sql":
{ Args: { "p_schema": string,"p_sort": string,"p_table": string }; Returns: Json
                           },
"dr_set_authors":
{ Args: { "p_authors": Json,"p_tag": string }; Returns: Json
                           },
"dr_set_changes":
{ Args: { "p_changes": Json,"p_tag": string }; Returns: Json
                           },
"dr_snapshot_build":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_snapshot_describe":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_snapshot_dump_page":
{ Args: { "p_limit": number,"p_offset": number,"p_table": string,"p_tag": string }; Returns: Json
                           },
"dr_snapshot_dump_set":
{ Args: { "p_dump": Json,"p_tag": string }; Returns: Json
                           },
"dr_snapshot_prepare":
{ Args: { "p_tag": string }; Returns: string
                           },
"dr_snapshot_program_slugs":
{ Args: { "p_tag": string }; Returns: (string)[]
                           },
"dr_snapshot_readable":
{ Args: { "p_tag": string }; Returns: boolean
                           },
"dr_snapshot_restore_begin":
{ Args: { "p_source"?: Json,"p_tables": Json,"p_tag": string }; Returns: string
                           },
"dr_snapshot_restore_seal":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_snapshot_schema":
{ Args: { "p_tag": string }; Returns: string
                           },
"dr_snapshot_scoped_columns":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"dr_snapshot_seal_internal":
{ Args: { "p_tag": string }; Returns: Json
                           },
"dr_visible_tags":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"dr_withdraw":
{ Args: { "p_affects"?: string,"p_reason": string,"p_replaced_by"?: string,"p_tag": string }; Returns: Json
                           },
"field_coverage":
{ Args: { "p_area_arcmin2": number,"p_area_deg2": number,"p_instrument_coverage": Json,"p_pixel_scale_arcsec": number }; Returns: Json
                           },
"filter_accessible_storage_keys":
{ Args: { "p_include_unpublished"?: boolean,"p_keys": (string)[],"p_program_slugs": (string)[] }; Returns: {
              "storage_key": string
            }[]
                           },
"filter_link_storage_keys":
{ Args: { "p_field"?: string,"p_include_drafts"?: boolean,"p_keys": (string)[],"p_observation"?: string,"p_program_slugs": (string)[] }; Returns: {
              "storage_key": string
            }[]
                           },
"fitsgl_dataset_is_public":
{ Args: { "p_band_scales"?: Json,"p_bands": (string)[],"p_field": string,"p_pixel_scale": string,"p_tiles": (string)[] }; Returns: boolean
                           },
"footprint_distance":
{ Args: { "dec": number,"footprint": (number)[],"ra": number }; Returns: number
                           },
"frozen_cal_version_column":
{ Args: { "p_schema": string }; Returns: string
                           },
"get_activity_feed":
{ Args: { "p_field_names"?: (string)[],"p_include_comments"?: boolean,"p_include_inspections"?: boolean,"p_include_system"?: boolean,"p_page"?: number,"p_page_size"?: number,"p_user_ids"?: (string)[] }; Returns: {
              "content": string,"edited_at": string,"field_name": string,"id": string,"new_value": number,"old_value": number,"subject_kind": string,"target_db_id": number,"target_display_id": string,"total_count": number,"ts": string,"type": string,"user_full_name": string,"user_id": string,"user_is_group_account": boolean
            }[]
                           },
"get_activity_users":
{ Args: Record<PropertyKey, never>; Returns: {
              "full_name": string,"user_id": string
            }[]
                           },
"get_adjacent_objects":
{ Args: { "p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_current_object_name": string,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_needs_review"?: boolean,"p_object_ids"?: (number)[],"p_observations"?: (string)[],"p_photo_z_max"?: number,"p_photo_z_min"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string }; Returns: {
              "current_index": number,"next_object_name": string,"prev_object_name": string,"total_count": number
            }[]
                           },
"get_admin_dashboard":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"get_admin_deploy_events":
{ Args: { "p_action"?: string,"p_field"?: string,"p_observation"?: string,"p_page"?: number,"p_page_size"?: number,"p_sort_column"?: string,"p_sort_direction"?: string }; Returns: {
              "action": string,"actor": string,"actor_name": string,"affected_count": number,"deployment_id": number,"field": string,"id": string,"observation": string,"occurred_at": string,"status_to": string,"total_count": number
            }[]
                           },
"get_admin_deployments":
{ Args: { "p_instrument"?: string,"p_page"?: number,"p_page_size"?: number,"p_sort_column"?: string,"p_sort_direction"?: string,"p_status"?: string }; Returns: {
              "cfpipe_version": string,"changelog": string,"completed_at": string,"deployed_at": string,"field": string,"id": number,"instrument": string,"n_spectra": number,"n_targets": number,"observation": string,"published_at": string,"revoked_at": string,"status": string,"total_count": number
            }[]
                           },
"get_admin_exposure_facets":
{ Args: Record<PropertyKey, never>; Returns: {
              "kind": string,"value": string
            }[]
                           },
"get_admin_exposure_neighbors":
{ Args: { "p_correction"?: string,"p_current_id": number,"p_detector"?: string,"p_field"?: string,"p_filter"?: string,"p_instrument"?: string,"p_review_status"?: string,"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_stage"?: string,"p_window"?: number }; Returns: {
              "id": number,"nav_position": number,"total_count": number
            }[]
                           },
"get_admin_exposures":
{ Args: { "p_correction"?: string,"p_detector"?: string,"p_field"?: string,"p_filter"?: string,"p_instrument"?: string,"p_page"?: number,"p_page_size"?: number,"p_review_status"?: string,"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_stage"?: string }; Returns: {
              "correction": string,"created_at": string,"date_obs": string,"dec_center": number,"detector": string,"field": string,"filename": string,"filter": string,"full_png_path": string,"id": number,"image_height": number,"image_width": number,"instrument": string,"mask_regions": Json,"notes": string,"png_path": string,"ra_center": number,"review_decided_at": string,"review_status": string,"stage": string,"total_count": number,"updated_at": string,"visit": string
            }[]
                           },
"get_admin_recent_activity":
{ Args: { "p_limit"?: number }; Returns: {
              "content": string,"display_id": string,"field_name": string,"id": string,"new_value": number,"old_value": number,"subject_kind": string,"ts": string,"type": string,"user_full_name": string,"user_id": string
            }[]
                           },
"get_admin_storage_facets":
{ Args: Record<PropertyKey, never>; Returns: {
              "kind": string,"value": string
            }[]
                           },
"get_admin_storage_objects":
{ Args: { "p_backend"?: string,"p_field"?: string,"p_observation"?: string,"p_page"?: number,"p_page_size"?: number,"p_product_type"?: string,"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_status"?: string }; Returns: {
              "backend": string,"cfpipe_version": string,"content_hash": string,"created_at": string,"exposure_ref": string,"field": string,"id": number,"instrument": string,"observation": string,"product_type": string,"size_bytes": number,"status": string,"storage_key": string,"total_count": number
            }[]
                           },
"get_csv_export_objects":
{ Args: { "p_after_object_name"?: string,"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_needs_review"?: boolean,"p_object_ids"?: (number)[],"p_page_size"?: number,"p_photo_z_max"?: number,"p_photo_z_min"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string }; Returns: {
              "band_columns": Json,"band_mag": number,"band_snr": number,"dec": number,"distance": number,"field": string,"gratings": string,"has_photometry": boolean,"last_data_change_at": string,"last_inspected_at": string,"last_inspected_by": string,"line_columns": Json,"line_snr": number,"lists": string,"max_exposure_time": number,"max_snr": number,"member_target_names": string,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_name": string,"photo_z": number,"photo_z_err_hi": number,"photo_z_err_lo": number,"photometry": Json,"programs": string,"ra": number,"redshift": number,"redshift_auto": number,"redshift_inspected": number,"redshift_quality": number,"spectrum_files": string,"version": number
            }[]
                           },
"get_csv_export_spectra":
{ Args: { "p_after_id"?: number,"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_do_not_use"?: boolean,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_needs_review"?: boolean,"p_observations"?: (string)[],"p_page_size"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string,"p_spectrum_ids"?: (number)[] }; Returns: {
              "band_columns": Json,"band_mag": number,"band_snr": number,"dec": number,"distance": number,"do_not_use": boolean,"exposure_time": number,"field": string,"filter": string,"fits_path": string,"grating": string,"last_inspected_at": string,"last_inspected_by": string,"line_columns": Json,"line_snr": number,"lists": string,"observation": string,"program_name": string,"program_slug": string,"ra": number,"redshift": number,"redshift_auto": number,"redshift_quality": number,"signal_to_noise": number,"spectrum_id": number,"spectrum_name": string,"target_name": string
            }[]
                           },
"get_database_overview":
{ Args: { "p_include_unpublished"?: boolean }; Returns: {
              "latest_cfpipe_version": string,"latest_deployed_at": string,"n_observations": number,"n_pointings": number,"n_programs": number,"n_spectra": number,"n_targets": number,"total_size_bytes": number
            }[]
                           },
"get_deploy_scope_version":
{ Args: { "p_scope_key": string,"p_scope_type": string }; Returns: number
                           },
"get_download_stats":
{ Args: { "p_days"?: number }; Returns: Json
                           },
"get_field_object_markers":
{ Args: { "p_cursor"?: string,"p_field": string,"p_include_unpublished"?: boolean,"p_page_size"?: number }; Returns: {
              "dec": number,"field": string,"member_target_names": (string)[],"n_spectra": number,"n_targets": number,"object_name": string,"programs": (string)[],"ra": number,"redshift": number,"redshift_quality": number
            }[]
                           },
"get_field_shutters":
{ Args: { "p_cursor"?: number,"p_dec_max"?: number,"p_dec_min"?: number,"p_field": string,"p_page_size"?: number,"p_ra_max"?: number,"p_ra_min"?: number }; Returns: {
              "aperture_height_arcsec": number,"aperture_name": string,"aperture_width_arcsec": number,"dec": number,"dither_id": number,"observation": string,"position_angle": number,"ra": number,"shape": string,"shutter_id": number,"shutter_idx": number,"shutter_state": string,"source_id": number,"target_name": string
            }[]
                           },
"get_filter_options":
{ Args: { "p_program_slugs": (string)[] }; Returns: {
              "fields": (string)[],"gratings": (string)[],"observations": (string)[],"photometry_bands": (string)[]
            }[]
                           },
"get_filtered_object_ids":
{ Args: { "p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_needs_review"?: boolean,"p_object_ids"?: (number)[],"p_observations"?: (string)[],"p_photo_z_max"?: number,"p_photo_z_min"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string }; Returns: {
              "object_name": string
            }[]
                           },
"get_filtered_objects_paginated":
{ Args: { "p_after_sort_num"?: number,"p_after_sort_text"?: string,"p_after_tiebreak"?: (string)[],"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_count"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_measurements_display_only"?: boolean,"p_needs_review"?: boolean,"p_object_ids"?: (number)[],"p_observations"?: (string)[],"p_page"?: number,"p_page_size"?: number,"p_photo_z_max"?: number,"p_photo_z_min"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_viewer_id"?: string }; Returns: {
              "has_more": boolean,"next_sort_num": number,"next_sort_text": string,"next_tiebreak": (string)[],"page": number,"page_size": number,"targets": Json,"total_count": number
            }[]
                           },
"get_filtered_spectra_paginated":
{ Args: { "p_after_sort_num"?: number,"p_after_sort_text"?: string,"p_after_tiebreak"?: (string)[],"p_band"?: string,"p_band_columns"?: Json,"p_band_mag_max"?: number,"p_band_mag_min"?: number,"p_band_snr_max"?: number,"p_band_snr_min"?: number,"p_comment_search"?: string,"p_comment_search_scope"?: string,"p_comment_user_id"?: string,"p_coord_dec"?: number,"p_coord_ra"?: number,"p_do_not_use"?: boolean,"p_fields"?: (string)[],"p_filter_programs"?: (string)[],"p_gratings"?: (string)[],"p_gratings_mode"?: string,"p_has_photometry"?: boolean,"p_include_count"?: boolean,"p_include_thumbnails"?: boolean,"p_include_unpublished"?: boolean,"p_inspected_only"?: boolean,"p_line"?: string,"p_line_columns"?: Json,"p_line_include_stale"?: boolean,"p_line_snr_max"?: number,"p_line_snr_min"?: number,"p_list_ids"?: (number)[],"p_list_ids_mode"?: string,"p_max_exposure_time_max"?: number,"p_max_exposure_time_min"?: number,"p_max_snr_max"?: number,"p_max_snr_min"?: number,"p_measurements_display_only"?: boolean,"p_needs_review"?: boolean,"p_observations"?: (string)[],"p_page"?: number,"p_page_size"?: number,"p_program_slugs": (string)[],"p_radius_degrees"?: number,"p_redshift_max"?: number,"p_redshift_min"?: number,"p_redshift_quality"?: (number)[],"p_search"?: string,"p_sort_column"?: string,"p_sort_direction"?: string,"p_spectrum_ids"?: (number)[] }; Returns: {
              "has_more": boolean,"next_sort_num": number,"next_sort_text": string,"next_tiebreak": (string)[],"page": number,"page_size": number,"targets": Json,"total_count": number
            }[]
                           },
"get_lifecycle_status":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"get_line_fits_for_sync":
{ Args: { "p_after_id"?: number,"p_include_counts"?: boolean,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_program_slugs": (string)[],"p_updated_since"?: string }; Returns: {
              "line_fit_records": Json,"total_count": number
            }[]
                           },
"get_lists_for_sync":
{ Args: { "p_include_unpublished"?: boolean,"p_user_id"?: string }; Returns: Json
                           },
"get_nearby_shutters":
{ Args: { "p_dec": number,"p_field"?: string,"p_ra": number,"p_radius_arcsec"?: number }; Returns: {
              "aperture_height_arcsec": number,"aperture_name": string,"aperture_width_arcsec": number,"dec": number,"dither_id": number,"observation": string,"position_angle": number,"ra": number,"shape": string,"shutter_idx": number,"shutter_state": string,"source_id": number,"target_name": string
            }[]
                           },
"get_nircam_field_summary":
{ Args: { "p_field": string }; Returns: {
              "center_dec": number,"center_ra": number,"coverage": Json,"coverage_area_arcmin2": number,"coverage_area_deg2": number,"display_name": string,"epochs": (string)[],"extensions": (string)[],"field": string,"filters": (string)[],"instruments": (string)[],"last_updated": string,"layout_key": string,"n_files": number,"pixel_scales": (string)[],"tiles": (string)[],"total_bytes": number
            }[]
                           },
"get_nircam_fields":
{ Args: Record<PropertyKey, never>; Returns: {
              "center_dec": number,"center_ra": number,"coverage": Json,"coverage_area_arcmin2": number,"coverage_area_deg2": number,"display_name": string,"field": string,"instruments": (string)[],"last_updated": string,"layout_key": string,"n_files": number,"n_filters": number,"n_tiles": number,"total_bytes": number
            }[]
                           },
"get_objects_for_sync":
{ Args: { "p_after_object_name"?: string,"p_filter_program_slugs"?: (string)[],"p_include_counts"?: boolean,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_program_slugs": (string)[],"p_updated_since"?: string,"p_user_id"?: string }; Returns: {
              "deleted_ids": (number)[],"objects": Json,"total_accessible_count": number,"total_count": number
            }[]
                           },
"get_objects_near":
{ Args: { "p_dec": number,"p_exclude_object_name"?: string,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_program_slugs": (string)[],"p_ra": number,"p_radius_degrees": number }; Returns: {
              "dec": number,"distance": number,"field": string,"gratings": (string)[],"n_spectra": number,"object_id": number,"object_name": string,"ra": number,"redshift": number,"redshift_quality": number
            }[]
                           },
"get_observation_manifest":
{ Args: { "p_include_unpublished"?: boolean,"p_obs_name": string,"p_program_slugs": (string)[] }; Returns: {
              "cfpipe_version": string,"file_hash": string,"file_size": number,"fits_path": string,"grating": string,"signal_to_noise": number,"spectrum_id": number,"spectrum_name": string,"target_name": string
            }[]
                           },
"get_observation_stats":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: {
              "cal_version": string,"cfpipe_version": string,"crds_context": string,"deployed_at": string,"deployed_by_full_name": string,"deployed_by_username": string,"field": string,"last_patch_at": string,"n_patches_since_full": number,"observation": string,"pointings": Json,"program_name": string,"program_slug": string,"reduced_at": string,"spectrum_count": number,"target_count": number,"total_size_bytes": number
            }[]
                           },
"get_observations_overview":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: {
              "cal_version": string,"cfpipe_version": string,"crds_context": string,"cycle": number,"deployed_at": string,"deployed_by_full_name": string,"deployed_by_username": string,"field": string,"gratings": (string)[],"last_patch_at": string,"n_patches_since_full": number,"observation": string,"pointing_count": number,"pointings": Json,"program_name": string,"program_slug": string,"reduced_at": string,"spectrum_count": number,"target_count": number,"total_size_bytes": number
            }[]
                           },
"get_photometry_for_sync":
{ Args: { "p_after_id"?: number,"p_include_counts"?: boolean,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_program_slugs": (string)[],"p_updated_since"?: string }; Returns: {
              "photometry_records": Json,"total_count": number
            }[]
                           },
"get_program_stats":
{ Args: Record<PropertyKey, never>; Returns: {
              "program_slug": string,"target_count": number,"user_access_count": number
            }[]
                           },
"get_programs_overview":
{ Args: Record<PropertyKey, never>; Returns: {
              "cycle": number,"description": string,"fields": (string)[],"gratings": (string)[],"is_public": boolean,"jwst_pids": (number)[],"last_reduced_at": string,"n_observations": number,"observations": (string)[],"pi_name": string,"program_name": string,"program_slug": string,"target_count": number
            }[]
                           },
"get_spectra_for_sync":
{ Args: { "p_after_spectrum_name"?: string,"p_include_counts"?: boolean,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_program_slugs": (string)[],"p_updated_since"?: string,"p_user_id"?: string }; Returns: {
              "deleted_ids": (number)[],"spectra": Json,"total_accessible_count": number,"total_count": number
            }[]
                           },
"get_storage_budget":
{ Args: Record<PropertyKey, never>; Returns: Json
                           },
"get_storage_objects_for_sync":
{ Args: { "p_after_id"?: number,"p_fields"?: (string)[],"p_include_counts"?: boolean,"p_include_unpublished"?: boolean,"p_limit"?: number,"p_observations"?: (string)[],"p_product_types"?: (string)[],"p_program_slugs": (string)[],"p_updated_since"?: string }; Returns: {
              "deleted_ids": (number)[],"objects": Json,"total_accessible_count": number,"total_count": number
            }[]
                           },
"get_sync_deletions":
{ Args: { "p_since": string }; Returns: {
              "row_ids": (number)[],"stream": string
            }[]
                           },
"get_user_profile_stats":
{ Args: { "p_user_id": string }; Returns: Json
                           },
"heartbeat_deploy_scope":
{ Args: { "p_actor"?: string,"p_host"?: string,"p_scope_key": string,"p_scope_type": string,"p_version"?: number }; Returns: boolean
                           },
"identify_files":
{ Args: { "p_files": Json,"p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: Json
                           },
"increment_tile_version":
{ Args: { "p_field": string,"p_filter": string }; Returns: undefined
                           },
"is_admin":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"is_group_account":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"is_link_account":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"line_fit_stale_redshift":
{ Args: { "p_fit_object_version": number,"p_fit_z_quality": number,"p_fit_z_used": number,"p_object_quality": number,"p_object_redshift": number,"p_object_version": number }; Returns: boolean
                           },
"line_fit_stale_spectrum":
{ Args: { "p_file_hash": string,"p_fit_science_hash": string,"p_fit_spectrum_hash": string,"p_science_hash": string }; Returns: boolean
                           },
"line_fits_upsert":
{ Args: { "p_rows": Json }; Returns: number
                           },
"lines_jsonb_of":
{ Args: { "p_spectrum_id": number,"p_tag"?: string }; Returns: Json
                           },
"link_allows_download":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"link_field":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"link_observation":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"link_sees_drafts":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"list_members_edit":
{ Args: { "p_action": string,"p_include_unpublished"?: boolean,"p_list_slug": string,"p_object_names": (string)[],"p_program_slugs": (string)[],"p_user_id": string }; Returns: Json
                           },
"live_needs_internal":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"lock_object_aggregate_targets":
{ Args: { "p_shared": boolean,"p_target_names": (string)[] }; Returns: undefined
                           },
"lock_object_aggregates":
{ Args: { "p_object_ids": (number)[] }; Returns: undefined
                           },
"log_deploy_event":
{ Args: { "p_action": string,"p_actor"?: string,"p_affected_count"?: number,"p_deployment_id"?: number,"p_field"?: string,"p_host"?: string,"p_metadata"?: Json,"p_observation"?: string }; Returns: string
                           },
"match_objects_to_positions":
{ Args: { "p_dec": (number)[],"p_list_id"?: number,"p_program_slugs": (string)[],"p_ra": (number)[],"p_radius_arcsec": number }; Returns: Json
                           },
"measurement_sort_key":
{ Args: { "p_band_columns": Json,"p_line_columns": Json,"p_sort_column": string }; Returns: string
                           },
"member_editable_list_ids":
{ Args: Record<PropertyKey, never>; Returns: number[]
                           },
"migrate_renamed_observation":
{ Args: { "p_apply"?: boolean,"p_force"?: boolean,"p_new": string,"p_old": string }; Returns: Json
                           },
"nircam_review_apply":
{ Args: { "p_changes": Json,"p_field": string }; Returns: Json
                           },
"nirspec_review_apply":
{ Args: { "p_changes": Json,"p_observation": string }; Returns: Json
                           },
"object_aggregate_exceptions":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: {
              "gratings": (string)[],"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"object_id": number,"observations": (string)[],"programs": (string)[],"search_text": string
            }[]
                           },
"object_band_columns":
{ Args: { "p_bands": Json,"p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: {
              "band_columns": Json,"object_id": number
            }[]
                           },
"object_band_values":
{ Args: { "p_band": string,"p_include_unpublished"?: boolean,"p_mag_max": number,"p_mag_min": number,"p_program_slugs": (string)[],"p_snr_max": number,"p_snr_min": number }; Returns: {
              "mag": number,"object_id": number,"snr": number
            }[]
                           },
"object_line_columns":
{ Args: { "p_include_stale": boolean,"p_include_unpublished"?: boolean,"p_lines": Json,"p_program_slugs": (string)[] }; Returns: {
              "line_columns": Json,"object_id": number
            }[]
                           },
"object_line_snr":
{ Args: { "p_include_stale": boolean,"p_include_unpublished"?: boolean,"p_line": string,"p_object_id": number,"p_program_slugs": (string)[] }; Returns: number
                           },
"object_line_values":
{ Args: { "p_include_stale": boolean,"p_include_unpublished"?: boolean,"p_line": string,"p_program_slugs": (string)[],"p_snr_max": number,"p_snr_min": number }; Returns: {
              "object_id": number,"snr": number
            }[]
                           },
"object_program_combination":
{ Args: { "p_include_unpublished": boolean,"p_object_ids": (number)[],"p_program_slugs": (string)[] }; Returns: {
              "gratings": (string)[],"include_unpublished": boolean,"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"object_id": number,"observations": (string)[],"programs": (string)[],"target_names": (string)[]
            }[]
                           },
"object_scoped_aggregates":
{ Args: { "p_include_unpublished"?: boolean,"p_object_id": number,"p_program_slugs": (string)[] }; Returns: {
              "gratings": (string)[],"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"observations": (string)[],"programs": (string)[]
            }[]
                           },
"object_scoped_aggregates_from_members":
{ Args: { "p_include_unpublished"?: boolean,"p_object_id": number,"p_program_slugs": (string)[] }; Returns: {
              "gratings": (string)[],"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"observations": (string)[],"programs": (string)[]
            }[]
                           },
"object_search_text":
{ Args: { "p_object_name": string,"p_observations": (string)[],"p_programs": (string)[],"p_target_names": (string)[] }; Returns: string
                           },
"objects_matching_band_filter":
{ Args: { "p_band": string,"p_include_unpublished"?: boolean,"p_mag_max": number,"p_mag_min": number,"p_program_slugs": (string)[],"p_snr_max": number,"p_snr_min": number }; Returns: number[]
                           },
"objects_matching_grating_filter":
{ Args: { "p_gratings": (string)[],"p_gratings_mode": string,"p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: number[]
                           },
"objects_matching_line_filter":
{ Args: { "p_include_stale": boolean,"p_include_unpublished"?: boolean,"p_line": string,"p_program_slugs": (string)[],"p_snr_max": number,"p_snr_min": number }; Returns: number[]
                           },
"objects_matching_observation_filter":
{ Args: { "p_include_unpublished"?: boolean,"p_observations": (string)[],"p_program_slugs": (string)[] }; Returns: number[]
                           },
"objects_scoped":
{ Args: { "p_include_unpublished"?: boolean,"p_program_slugs": (string)[] }; Returns: {
              "aggregates_scoped": boolean,"created_at": string,"dec": number,"field": string,"gratings": (string)[],"has_photometry": boolean,"has_published_spectrum": boolean,"inspected_used_auto": boolean,"is_active": boolean,"is_public": boolean,"last_data_change_at": string,"last_inspected_at": string,"last_inspected_by": string,"last_inspected_by_uuid": string,"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_id": number,"object_name": string,"observations": (string)[],"photo_z": number,"photo_z_err_hi": number,"photo_z_err_lo": number,"programs": (string)[],"ra": number,"redshift": number,"redshift_auto": number,"redshift_auto_spectrum_id": number,"redshift_inspected": number,"redshift_quality": number,"reviewed_spectrum_ids": (number)[],"search_text": string,"updated_at": string,"version": number
            }[]
                           },
"objects_scoped_with":
{ Args: { "p_exception_ids": (number)[],"p_exceptions": (Database["public"]['CompositeTypes']["object_scoped_values"])[],"p_include_unpublished": boolean,"p_program_slugs": (string)[] }; Returns: {
              "aggregates_scoped": boolean,"created_at": string,"dec": number,"field": string,"gratings": (string)[],"has_photometry": boolean,"has_published_spectrum": boolean,"inspected_used_auto": boolean,"is_active": boolean,"is_public": boolean,"last_data_change_at": string,"last_inspected_at": string,"last_inspected_by": string,"last_inspected_by_uuid": string,"max_exposure_time": number,"max_snr": number,"n_spectra": number,"n_targets": number,"needs_review": boolean,"object_id": number,"object_name": string,"observations": (string)[],"photo_z": number,"photo_z_err_hi": number,"photo_z_err_lo": number,"programs": (string)[],"ra": number,"redshift": number,"redshift_auto": number,"redshift_auto_spectrum_id": number,"redshift_inspected": number,"redshift_quality": number,"reviewed_spectrum_ids": (number)[],"search_text": string,"updated_at": string,"version": number
            }[]
                           },
"pointings_from_jsonb":
{ Args: { "p_observation": string,"p_pointings": Json }; Returns: {
              "date_obs_end": string | null,
"date_obs_start": string | null,
"dec": number | null,
"exposure_time": number | null,
"filters": (string)[] | null,
"footprint": (number)[] | null,
"gratings": (string)[] | null,
"jwst_observation_ids": (string)[] | null,
"jwst_program_id": number | null,
"msa_metadata_file": string | null,
"msa_metadata_id": number | null,
"n_dithers": number | null,
"n_exposures": number | null,
"observation": string,
"pointing_id": number,
"position_angle": number | null,
"ra": number | null,
"visit_ids": (string)[] | null
            }[]
                          SetofOptions: {
        from: "*"
        to: "pointings"
        isOneToOne: false
        isSetofReturn: true
      } },
"readable_program_slugs":
{ Args: { "p_public": (string)[] }; Returns: (string)[]
                           },
"recompute_has_published_spectrum":
{ Args: { "p_field"?: string,"p_target_names"?: (string)[] }; Returns: Json
                           },
"recompute_line_fit_stale":
{ Args: { "p_spectrum_ids": (number)[] }; Returns: number
                           },
"recompute_needs_review":
{ Args: { "p_object_ids": (number)[] }; Returns: number
                           },
"recompute_object_search_text":
{ Args: { "p_object_ids"?: (number)[] }; Returns: number
                           },
"recompute_target_aggregates":
{ Args: { "p_target_names": (string)[] }; Returns: number
                           },
"redeem_access_code":
{ Args: { "p_code": string }; Returns: Json
                           },
"redshift_source_rule":
{ Args: { "p_auto_spectrum_id": number,"p_ids": (number)[],"p_in_view": (boolean)[],"p_inspected": number,"p_names": (string)[],"p_reviewed": (number)[],"p_used_auto": boolean,"p_z": number,"p_z_autos": (number)[] }; Returns: string
                           },
"refresh_all_matviews":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"refresh_filter_options":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"refresh_object_aggregate_mismatches":
{ Args: { "p_object_ids": (number)[] }; Returns: undefined
                           },
"refresh_object_program_aggregates":
{ Args: { "p_object_ids": (number)[] }; Returns: undefined
                           },
"refresh_observations_overview":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"refresh_programs_overview":
{ Args: Record<PropertyKey, never>; Returns: undefined
                           },
"release_data_schema":
{ Args: { "p_tag": string }; Returns: string
                           },
"release_data_signed_out":
{ Args: Record<PropertyKey, never>; Returns: boolean
                           },
"release_deploy_scope":
{ Args: { "p_actor"?: string,"p_host"?: string,"p_scope_key": string,"p_scope_type": string,"p_version"?: number }; Returns: boolean
                           },
"release_neighbors":
{ Args: { "p_direction": string,"p_name": string,"p_name_col": string,"p_sort": string,"p_table": string,"p_tag": string,"p_tree": Json }; Returns: Json
                           },
"release_query":
{ Args: { "p_after"?: Json,"p_count"?: boolean,"p_direction"?: string,"p_limit"?: number,"p_offset"?: number,"p_sort"?: string,"p_table": string,"p_tag": string,"p_tree"?: Json }; Returns: Json
                           },
"release_query_correlations":
{ Args: { "p_schema": string }; Returns: Json
                           },
"release_query_whitelist":
{ Args: { "p_schema": string }; Returns: Json
                           },
"release_summary":
{ Args: { "p_tag": string }; Returns: Json
                           },
"relink_list_members_for_field":
{ Args: { "p_field": string }; Returns: Json
                           },
"relink_photometry_for_field":
{ Args: { "p_field": string }; Returns: Json
                           },
"remove_observation_storage_rows":
{ Args: { "p_keys": (string)[],"p_observation": string }; Returns: number
                           },
"retain_required_hashes":
{ Args: { "p_hashes": (string)[] }; Returns: (string)[]
                           },
"revoke_all_user_refresh_tokens":
{ Args: { "p_user_id": string }; Returns: number
                           },
"revoke_refresh_token":
{ Args: { "p_token_id": string,"p_user_id": string }; Returns: boolean
                           },
"rotate_refresh_token":
{ Args: { "p_client_ip"?: string,"p_expires_at": string,"p_new_token_hash": string,"p_old_token_hash": string,"p_user_agent"?: string }; Returns: {
              "new_token_id": string,"success": boolean,"user_id": string
            }[]
                           },
"scoped_program_slugs":
{ Args: { "p_program_slugs": (string)[] }; Returns: (string)[]
                           },
"seed_reviewed_spectra":
{ Args: { "p_after_id"?: number,"p_dry_run"?: boolean,"p_limit"?: number,"p_object_ids"?: (number)[] }; Returns: Json
                           },
"set_comment_deleted":
{ Args: { "p_comment_id": number,"p_deleted": boolean }; Returns: undefined
                           },
"set_deployment_status":
{ Args: { "p_actor"?: string,"p_deployment_id": number,"p_host"?: string,"p_to": string }; Returns: Json
                           },
"set_field_coverage":
{ Args: { "p_coverage": Json,"p_field": string,"p_instrument": string }; Returns: undefined
                           },
"set_field_footprint":
{ Args: { "p_field": string,"p_footprint": Json,"p_instrument": string }; Returns: undefined
                           },
"set_spectra_deploy_status":
{ Args: { "p_action"?: string,"p_actor"?: string,"p_deployment_id"?: number,"p_host"?: string,"p_spectrum_db_ids": (number)[],"p_to": string }; Returns: Json
                           },
"show_limit":
{ Args: Record<PropertyKey, never>; Returns: number
                           },
"show_trgm":
{ Args: { "": string }; Returns: (string)[]
                           },
"snapshot_neighbors":
{ Args: { "p_direction": string,"p_name": string,"p_name_col": string,"p_sort": string,"p_table": string,"p_tag": string,"p_tree": Json }; Returns: Json
                           },
"snapshot_query":
{ Args: { "p_after"?: Json,"p_count"?: boolean,"p_direction"?: string,"p_limit"?: number,"p_offset"?: number,"p_sort"?: string,"p_table": string,"p_tag": string,"p_tree"?: Json }; Returns: Json
                           },
"snapshot_summary":
{ Args: { "p_tag": string }; Returns: Json
                           },
"spectra_matching_line_filter":
{ Args: { "p_include_stale": boolean,"p_line": string,"p_snr_max": number,"p_snr_min": number }; Returns: number[]
                           },
"spectrum_filter_from_path":
{ Args: { "p_fits_path": string }; Returns: string
                           },
"sql_reader_password":
{ Args: Record<PropertyKey, never>; Returns: string
                           },
"sql_reader_programs":
{ Args: Record<PropertyKey, never>; Returns: (string)[]
                           },
"sql_session_close":
{ Args: { "p_backend_pid": number }; Returns: undefined
                           },
"sql_session_open":
{ Args: { "p_backend_pid": number,"p_program_slugs": (string)[],"p_user_id": string }; Returns: undefined
                           },
"sync_photometry_to_objects":
{ Args: { "p_field": string }; Returns: number
                           },
"sync_snapshot_begin":
{ Args: { "p_format_version": number }; Returns: {
              "completed_at": string | null,
"created_at": string,
"error": string | null,
"files": NonNullable<Json>,
"format_version": number,
"id": number,
"public_programs": (string)[],
"started_at": string,
"status": string
            }[]
                          SetofOptions: {
        from: "*"
        to: "sync_snapshots"
        isOneToOne: false
        isSetofReturn: true
      } },
"update_api_key_last_used":
{ Args: { "key_hash_input": string }; Returns: undefined
                           },
"validate_api_key":
{ Args: { "key_hash_input": string }; Returns: {
              "is_valid": boolean,"user_id": string
            }[]
                           },
"validate_refresh_token":
{ Args: { "p_token_hash": string }; Returns: {
              "is_valid": boolean,"token_id": string,"user_id": string
            }[]
                           },
"viewable_list_ids":
{ Args: Record<PropertyKey, never>; Returns: number[]
                           }
          }
          Enums: {
            [_ in never]: never
          }
          CompositeTypes: {
            "object_scoped_values": {
                        "object_id": number | null,"programs": (string)[] | null,"gratings": (string)[] | null,"observations": (string)[] | null,"n_targets": number | null,"n_spectra": number | null,"max_snr": number | null,"max_exposure_time": number | null,"search_text": string | null
                      }
          }
        }
}

type DatabaseWithoutInternals = Omit<Database, '__InternalSupabase'>

type DefaultSchema = DatabaseWithoutInternals[Extract<keyof Database, "public">]

export type Tables<
  DefaultSchemaTableNameOrOptions extends
    | keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
        DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? (DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"] &
      DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Views"])[TableName] extends {
      Row: infer R
    }
    ? R
    : never
  : DefaultSchemaTableNameOrOptions extends keyof (DefaultSchema["Tables"] & DefaultSchema["Views"])
  ? (DefaultSchema["Tables"] & DefaultSchema["Views"])[DefaultSchemaTableNameOrOptions] extends {
      Row: infer R
    }
    ? R
    : never
  : never

export type TablesInsert<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Insert: infer I
    }
    ? I
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
  ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
      Insert: infer I
    }
    ? I
    : never
  : never

export type TablesUpdate<
  DefaultSchemaTableNameOrOptions extends
    | keyof DefaultSchema["Tables"]
    | { schema: keyof DatabaseWithoutInternals },
  TableName extends DefaultSchemaTableNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"]
    : never = never
> = DefaultSchemaTableNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaTableNameOrOptions["schema"]]["Tables"][TableName] extends {
      Update: infer U
    }
    ? U
    : never
  : DefaultSchemaTableNameOrOptions extends keyof DefaultSchema["Tables"]
  ? DefaultSchema["Tables"][DefaultSchemaTableNameOrOptions] extends {
      Update: infer U
    }
    ? U
    : never
  : never

export type Enums<
  DefaultSchemaEnumNameOrOptions extends
    | keyof DefaultSchema["Enums"]
    | { schema: keyof DatabaseWithoutInternals },
  EnumName extends DefaultSchemaEnumNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"]
    : never = never
> = DefaultSchemaEnumNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[DefaultSchemaEnumNameOrOptions["schema"]]["Enums"][EnumName]
  : DefaultSchemaEnumNameOrOptions extends keyof DefaultSchema["Enums"]
  ? DefaultSchema["Enums"][DefaultSchemaEnumNameOrOptions]
  : never

export type CompositeTypes<
  PublicCompositeTypeNameOrOptions extends
    | keyof DefaultSchema["CompositeTypes"]
    | { schema: keyof DatabaseWithoutInternals },
  CompositeTypeName extends PublicCompositeTypeNameOrOptions extends {
    schema: keyof DatabaseWithoutInternals
  }
    ? keyof DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"]
    : never = never
> = PublicCompositeTypeNameOrOptions extends { schema: keyof DatabaseWithoutInternals }
  ? DatabaseWithoutInternals[PublicCompositeTypeNameOrOptions["schema"]]["CompositeTypes"][CompositeTypeName]
  : PublicCompositeTypeNameOrOptions extends keyof DefaultSchema["CompositeTypes"]
  ? DefaultSchema["CompositeTypes"][PublicCompositeTypeNameOrOptions]
  : never

export const Constants = {
  "public": {
          Enums: {
            
          }
        }
} as const
