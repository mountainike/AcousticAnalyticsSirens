program nord2000_driver
    implicit none

    ! ------------------------------------------------------------------
    ! Interface to the vendor DLL's sole export. Argument order/types/
    ! VALUE attributes must match CallNord.for exactly - there is no
    ! compiler-side check against the DLL, a mismatch here corrupts the
    ! call silently rather than failing to link.
    ! ------------------------------------------------------------------
    interface
        integer function CallNord(nprof, dist, elev, imp, xyzsrc, xyzrec, &
                        nfreq, freq, u, t0, z0, dtdz, Cv2, Ct2, sdtdz, su, &
                        tree_density, tree_radius, tree_height, attbnd, model_type)
            !DEC$ ATTRIBUTES DLLIMPORT :: CallNord
            !DEC$ ATTRIBUTES ALIAS:'CALLNORD' :: CallNord
            integer, value :: nfreq, nprof
            real*8, intent(in) :: dist(nprof), elev(nprof), imp(nprof)
            real*8, intent(in) :: xyzsrc(3), xyzrec(3), freq(nfreq)
            real*8, value :: u, t0, z0, dtdz
            real*8, value :: Cv2, Ct2, sdtdz, su
            real*8, value :: tree_density, tree_radius, tree_height
            real, intent(out) :: attbnd(nfreq)
            ! compro21's imldtype diagnostic - see CallNord.for's docblock
            ! for the full decode table and caveats (value 2 is ambiguous
            ! between two distinct cases; flat_mixed never sets it).
            integer, intent(out) :: model_type
        end function CallNord
    end interface

    integer, parameter :: MAX_BANDS = 30
    real*8, parameter :: PI = 3.14159265358979d0

    ! --- namelist inputs (the input deck) ---
    integer :: n_receivers, n_samples, nfreq
    real*8 :: freq(MAX_BANDS)
    real*8 :: src_height_agl
    real*8 :: t0, z0, dtdz, cv2, ct2, sdtdz, su
    real*8 :: tree_density, tree_radius, tree_height
    real*8 :: wind_speed_ms, wind_from_deg
    character(len=255) :: terrain_file, results_file

    namelist /NORD2000_RUN/ n_receivers, n_samples, nfreq, freq, &
        src_height_agl, t0, z0, dtdz, cv2, ct2, sdtdz, su, &
        tree_density, tree_radius, tree_height, &
        wind_speed_ms, wind_from_deg, terrain_file, results_file

    ! --- per-receiver working data ---
    real*8, allocatable :: dist(:), elev(:), imp(:)
    real, allocatable :: attbnd(:)
    real*8 :: xyzsrc(3), xyzrec(3)
    integer :: rec_idx, i, ierr, in_unit, out_unit, deck_unit, model_type
    real*8 :: receiver_height_agl, bearing_deg
    real*8 :: wind_toward_deg, u_wind
    character(len=255) :: deck_file

    ! ------------------------------------------------------------------
    ! Terrain file (input, stream binary), one fixed-length record per
    ! receiver, written in the order CalculationJob's receiver list is
    ! iterated on the Python side:
    !   receiver_index       int32
    !   receiver_height_agl  real64   (z_agl, meters)
    !   bearing_deg          real64   (compass bearing, source -> receiver)
    !   dist(n_samples)      real64
    !   elev(n_samples)      real64
    !   imp(n_samples)       real64
    !
    ! Results file (output, stream binary), one record per receiver,
    ! same order:
    !   receiver_index        int32
    !   attenuation(nfreq)    real32  (matches CallNord's attbnd kind)
    ! ------------------------------------------------------------------

    call get_command_argument(1, deck_file)
    open(newunit=deck_unit, file=trim(deck_file), status='old', action='read')
    read(deck_unit, nml=NORD2000_RUN)
    close(deck_unit)

    allocate(dist(n_samples), elev(n_samples), imp(n_samples))
    allocate(attbnd(nfreq))

    xyzsrc = (/ 0.0d0, 0.0d0, src_height_agl /)

    ! Wind convention: wind_from_deg is meteorological ("wind FROM"),
    ! e.g. 270 = wind from the west. Confirm this matches whatever
    ! supplies it upstream before trusting downwind/upwind results.
    wind_toward_deg = wind_from_deg + 180.0d0

    open(newunit=in_unit, file=trim(terrain_file), access='stream', &
         form='unformatted', status='old', action='read')
    open(newunit=out_unit, file=trim(results_file), access='stream', &
         form='unformatted', status='replace', action='write')

    do i = 1, n_receivers
        read(in_unit) rec_idx, receiver_height_agl, bearing_deg, dist, elev, imp

        ! u: wind speed component along the propagation direction.
        ! +: downwind (wind blowing toward the receiver), -: upwind.
        u_wind = wind_speed_ms * cos((bearing_deg - wind_toward_deg) * PI / 180.0d0)

        xyzrec = (/ 0.0d0, 0.0d0, receiver_height_agl /)

        ierr = CallNord(n_samples, dist, elev, imp, xyzsrc, xyzrec, &
                         nfreq, freq(1:nfreq), u_wind, t0, z0, dtdz, &
                         cv2, ct2, sdtdz, su, &
                         tree_density, tree_radius, tree_height, attbnd, model_type)

        print *, 'receiver', rec_idx, ' nfreq=', nfreq, ' ierr=', ierr, &
                 ' model_type=', model_type

        write(out_unit) rec_idx, attbnd
    end do

    close(in_unit)
    close(out_unit)

end program nord2000_driver
